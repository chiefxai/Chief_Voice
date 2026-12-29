import { useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react';
import { createPortal } from 'react-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, Divider, Drawer, IconButton, LinearProgress,
  InputAdornment, Menu as MuiMenu, MenuItem, Paper, Skeleton, Stack, TablePagination, TextField, Tooltip, Typography,
} from '@mui/material';
import {
  Activity, AudioLines, Check, ChevronDown, ChevronRight,
  BookOpen, FileSpreadsheet, GitBranch, LayoutDashboard, List, Menu, Mic, PanelLeftClose, PanelLeftOpen, Phone, PhoneCall, PhoneIncoming, Plus, RefreshCw,
  CircleDollarSign, ExternalLink, Filter, Gauge, LogOut, Maximize2, Minimize2, Moon, MoreVertical, Search, Send, SlidersHorizontal, Sparkles, Sun, UserRound, UsersRound, Waves, Wifi, X,
  Settings2, Trash2,
} from 'lucide-react';
import {
  api, AgentProfile, Call, customer, customerPath, deleteWorkspace, errorMessage, getAgents, getCall, getCalls, getCallsPage, getCapacity, getWorkspaces, type PageInfo,
  getFeatureFlags, getRecording, getWorkspaceCredits, getWorkspaceSubscriptionPlan, Outbound, Route, WorkspaceCredits,
  WorkspaceSubscriptionPlan,
} from './api';
import PhoneNumbersPage from './PhoneNumbersPage';
import WebSocketPage from './WebSocketPage';
import UsagePage from './UsagePage';
import { LoadingState } from './LoadingState';
import { PromptVariableFields, promptVariableNames } from './PromptVariables';
import { ResizableTable } from './ResizableTable';
import { DEFAULT_TABLE_PAGE_SIZE } from './pagination';
import DateRangeFilter, { defaultDateRange, type DateRange } from './DateRangeFilter';
import { AudioWavePlayer } from './AudioWavePlayer';
import MCPMark from './MCPMark';
import { TableSkeletonRows } from './TableLoadingSkeleton';
import KnowledgeBasePage from './KnowledgeBasePage';
import MCPServersPage from './MCPServersPage';
import PlatformPricingPage from './PlatformPricingPage';
import PlatformCreditsPage from './PlatformCreditsPage';
import PlatformCallCapacityPage from './PlatformCallCapacityPage';
import FeatureFlagsPage from './FeatureFlagsPage';
import PlatformAnalyticsPage from './PlatformAnalyticsPage';
import PlatformCatalogPage, { type PlatformCatalogCategory } from './PlatformCatalogPage';
import DocumentationPage from './DocumentationPage';
import { useToast } from './ToastProvider';
import { switchWorkspace } from './workspace';
import AgentsPage from './AgentsPage';
import { useColorMode } from './ColorModeProvider';
import AuthPage from './AuthPage';
import WorkspaceTeamDialog from './WorkspaceTeamDialog';
import SettingsPage from './SettingsPage';
import { PermissionsProvider, usePermissions } from './Permissions';
import { AuthSession, getAuthSession, logout, WorkspaceRole } from './api';
import { recordUiAction } from './telemetry';
import { Navigate, Route as RouterRoute, Routes, useLocation, useNavigate } from 'react-router-dom';

type Page = 'Overview' | 'Call history' | 'Usage' | 'Inbound' | 'Outbound' | 'WebSocket' | 'Agents' | 'Workflows' | 'Phone numbers' | 'Knowledge base' | 'MCP servers' | 'Settings' | 'Platform pricing' | 'Feature flags';
type Destination = Page | 'Voice studio';
const PAGE_REFRESH_WINDOW_MS = 2 * 60_000;
const PAGE_QUERY_KEY_PREFIXES: Partial<Record<Page, ReadonlyArray<readonly unknown[]>>> = {
  Overview: [['calls-summary'], ['capacity'], ['workspace-credits'], ['workspace-subscription-plan'], ['recording']],
  'Call history': [['call-history-page'], ['call-detail'], ['transcript'], ['analysis']],
  Usage: [['usage-calls-page'], ['workspace-credits'], ['usage-pricing'], ['telephony-config'], ['provider-profiles']],
  Inbound: [['inbound-call-history-page'], ['calls-summary'], ['capacity']],
  Outbound: [['calls-summary'], ['capacity'], ['agents']],
  Agents: [['agents'], ['knowledge-bases'], ['mcp-servers'], ['telephony-config'], ['recording'], ['workspace-settings'], ['provider-profiles'], ['capacity'], ['phone-test-status']],
  'Knowledge base': [['knowledge-bases'], ['knowledge-base']],
  'MCP servers': [['mcp-servers']],
  'Phone numbers': [['telephony-config'], ['provider-profiles'], ['provider-numbers'], ['capacity'], ['agents']],
  WebSocket: [['provider-profiles']],
  Settings: [['workspace-settings'], ['workspace-subscription-plan'], ['recording']],
};
const pagePaths: Record<Page, string> = {
  Overview: '/', 'Call history': '/calls', Usage: '/usage', Inbound: '/inbound', Outbound: '/outbound',
  WebSocket: '/websocket', Agents: '/agents', Workflows: '/workflows', 'Phone numbers': '/phone-numbers',
  'Knowledge base': '/knowledge-base', 'MCP servers': '/mcp-servers', Settings: '/settings', 'Platform pricing': '/platform/pricing',
  'Feature flags': '/platform/features',
};
const pageForPath = (path: string): Page | undefined =>
  path.startsWith(`${pagePaths['Call history']}/`) ? 'Call history'
    : path.startsWith(`${pagePaths.Agents}/`) ? 'Agents'
    : path.startsWith(`${pagePaths.WebSocket}/`) ? 'WebSocket'
    : (Object.entries(pagePaths) as [Page, string][]).find(([, route]) => route === path)?.[0];
const groups: { title: string; items: { name: Page; icon: typeof Activity }[] }[] = [
  { title: '', items: [{ name: 'Overview', icon: LayoutDashboard }] },
  { title: 'Calls', items: [
    { name: 'Call history', icon: List }, { name: 'Inbound', icon: PhoneIncoming },
    { name: 'Outbound', icon: PhoneCall },
  ] },
  { title: 'Agent setup', items: [
    { name: 'Agents', icon: AudioLines }, { name: 'Workflows', icon: GitBranch }, { name: 'Knowledge base', icon: BookOpen },
    { name: 'MCP servers', icon: MCPMark },
  ] },
  { title: 'Deploy', items: [
    { name: 'Phone numbers', icon: Phone }, { name: 'WebSocket', icon: Wifi },
  ] },
  { title: 'Workspace', items: [
    { name: 'Usage', icon: Activity }, { name: 'Settings', icon: Settings2 },
  ] },
];
const featureForPage: Partial<Record<Page, string>> = {
  Overview: 'overview', 'Call history': 'call_history', Usage: 'usage', Inbound: 'inbound', Outbound: 'outbound',
  WebSocket: 'websocket', Agents: 'agents', Workflows: 'workflows', 'Phone numbers': 'phone_numbers',
  'Knowledge base': 'knowledge_base', 'MCP servers': 'mcp_servers', 'Platform pricing': 'platform_pricing',
};

function BrandMark() {
  return <img className="brand-mark" src="/chiefvoice-logo.png" alt="" />;
}
function SidebarLogo({ collapsed, interactive, onToggle }: {
  collapsed: boolean; interactive: boolean; onToggle: () => void;
}) {
  if (!interactive) return <span className="sidebar-logo-static"><BrandMark /></span>;
  return <button type="button" className="sidebar-logo-control" aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
    title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'} onClick={onToggle}>
    <BrandMark />
    <span className="sidebar-collapse-glyph" aria-hidden="true">
      {collapsed ? <PanelLeftOpen size={18} /> : <PanelLeftClose size={18} />}
    </span>
  </button>;
}
function MobileBottomNav({ items, moreGroups, active, onSelect, onProfile, showDocumentation = false }: {
  items: { name: string; label?: string; icon: typeof Activity }[];
  moreGroups: { title: string; items: { name: string; icon: typeof Activity }[] }[];
  active: string;
  onSelect: (name: string) => void;
  onProfile: (anchor: HTMLElement) => void;
  showDocumentation?: boolean;
}) {
  const [moreAnchor, setMoreAnchor] = useState<HTMLElement | null>(null);
  const primaryNames = new Set(items.map(item => item.name));
  const isMoreActive = moreGroups.some(group => group.items.some(item => item.name === active));
  return <nav className="mobile-bottom-nav" aria-label="Primary navigation">
    {items.map(({ name, label, icon: Icon }) => <button type="button" key={name}
      className={'mobile-bottom-nav-item' + (active === name ? ' is-active' : '')}
      aria-label={label || name} aria-current={active === name ? 'page' : undefined}
      onClick={() => onSelect(name)}>
      <Icon size={19} strokeWidth={1.8} /><span>{label || name}</span>
    </button>)}
    <button type="button" className={'mobile-bottom-nav-item' + (isMoreActive ? ' is-active' : '')}
      aria-label="More navigation options" aria-haspopup="menu" aria-expanded={Boolean(moreAnchor)}
      aria-current={isMoreActive ? 'page' : undefined} onClick={event => setMoreAnchor(event.currentTarget)}>
      <MoreVertical size={19} strokeWidth={1.8} /><span>More</span>
    </button>
    <MuiMenu
      anchorEl={moreAnchor}
      open={Boolean(moreAnchor)}
      onClose={() => setMoreAnchor(null)}
      anchorOrigin={{ vertical: 'top', horizontal: 'right' }}
      transformOrigin={{ vertical: 'bottom', horizontal: 'right' }}
      slotProps={{ paper: { className: 'mobile-more-menu-paper' } }}
    >
      {moreGroups.flatMap(group => {
        const remaining = group.items.filter(item => !primaryNames.has(item.name));
        if (!remaining.length) return [];
        return [
          ...(group.title ? [<MenuItem key={`heading-${group.title}`} disabled className="mobile-more-menu-heading">{group.title}</MenuItem>] : []),
          ...remaining.map(({ name, icon: Icon }) => <MenuItem key={name} selected={active === name}
            onClick={() => { setMoreAnchor(null); onSelect(name); }}>
            <Icon size={17} strokeWidth={1.8} /><span>{name}</span>
          </MenuItem>),
        ];
      })}
      {showDocumentation && <MenuItem component="a" href="/documentation" target="_blank" rel="noopener noreferrer">
        <BookOpen size={17} /><span>Documentation</span><ExternalLink size={14} className="mobile-more-docs-external" />
      </MenuItem>}
      <Divider />
      <MenuItem onClick={() => {
        const anchor = moreAnchor;
        setMoreAnchor(null);
        if (anchor) onProfile(anchor);
      }}>
        <UserRound size={17} /><span>Account and preferences</span>
      </MenuItem>
    </MuiMenu>
  </nav>;
}
function WorkspaceSwitcher({ compact = false, sidebar = false }: { compact?: boolean; sidebar?: boolean }) {
  const notify = useToast();
  const queryClient = useQueryClient();
  const [anchor, setAnchor] = useState<HTMLElement | null>(null);
  const [creating, setCreating] = useState(false);
  const [deletingWorkspace, setDeletingWorkspace] = useState<{ id: string; label: string } | null>(null);
  const [name, setName] = useState('');
  const workspaces = useQuery({ queryKey: ['workspaces'], queryFn: getWorkspaces });
  const current = workspaces.data?.find(w => w.id === customer);
  const create = useMutation({
    mutationFn: async () => (await api.post<{ id: string; label: string }>('/workspaces', { label: name.trim() })).data,
    onSuccess: workspace => { setCreating(false); switchWorkspace(workspace.id); },
    onError: e => notify(errorMessage(e), 'error'),
  });
  const remove = useMutation({
    mutationFn: (workspaceId: string) => deleteWorkspace(workspaceId),
    onSuccess: (_result, workspaceId) => {
      const remaining = workspaces.data?.filter(w => w.id !== workspaceId) || [];
      setDeletingWorkspace(null);
      void queryClient.invalidateQueries({ queryKey: ['workspaces'] });
      void queryClient.invalidateQueries({ queryKey: ['auth-session'] });
      notify('Workspace deleted', 'success');
      if (workspaceId === customer && remaining[0]) switchWorkspace(remaining[0].id);
    },
    onError: e => notify(errorMessage(e), 'error'),
  });
  return <>
    <button type="button" className={'workspace-brand ' + (compact ? 'compact ' : '') + (sidebar ? 'sidebar-workspace-switcher' : '')} aria-haspopup="menu"
      aria-expanded={!!anchor} title="Switch workspace" onClick={e => setAnchor(e.currentTarget)}>
      {sidebar ? <span className="workspace-label"><strong>{current?.label || customer}</strong></span> : <>
        <BrandMark />
        <span className="workspace-label"><strong>ChiefVoice</strong><small>{current?.label || customer}</small></span>
      </>}
      <ChevronDown className="workspace-chevron" size={15} aria-hidden="true" />
    </button>
    <MuiMenu anchorEl={anchor} open={!!anchor} onClose={() => setAnchor(null)}>
      {workspaces.isPending && <MenuItem disabled><LoadingState label="Loading workspaces…" variant="compact" /></MenuItem>}
      {workspaces.isError && <MenuItem disabled>Workspaces unavailable</MenuItem>}
      {workspaces.data?.length === 0 && <MenuItem disabled>No workspaces available</MenuItem>}
      {workspaces.data?.map(w => <MenuItem key={w.id} selected={w.id === customer}
        onClick={() => { setAnchor(null); switchWorkspace(w.id); }}>
        <span style={{ flex: 1 }}>{w.label}</span>{w.id === customer && <Check size={16} />}
        {w.role === 'owner' && w.deletable && <Tooltip title={`Delete ${w.label}`}>
          <IconButton size="small" aria-label={`Delete ${w.label}`} onClick={event => {
            event.stopPropagation(); setAnchor(null); remove.reset(); setDeletingWorkspace({ id: w.id, label: w.label });
          }} sx={{ ml: 1 }}><Trash2 size={16} /></IconButton>
        </Tooltip>}
      </MenuItem>)}
      <Divider />
      <MenuItem onClick={() => { setAnchor(null); setName(''); create.reset(); setCreating(true); }}>
        <Plus size={17} style={{ marginRight: 10 }} /> Create workspace
      </MenuItem>
    </MuiMenu>
    <Dialog open={creating} onClose={create.isPending ? undefined : () => setCreating(false)} fullWidth maxWidth="xs">
      <DialogTitle>Create workspace</DialogTitle>
      <DialogContent><TextField autoFocus fullWidth label="Workspace name" value={name} sx={{ mt: 1 }}
        onChange={e => setName(e.target.value)} slotProps={{ htmlInput: { maxLength: 80 } }}
        onKeyDown={e => { if (e.key === 'Enter' && name.trim() && !create.isPending) create.mutate(); }} />
        {create.isError && <Alert severity="error" sx={{ mt: 2 }}>{errorMessage(create.error)}</Alert>}
      </DialogContent>
      <DialogActions><Button onClick={() => setCreating(false)} disabled={create.isPending}>Cancel</Button>
        <Button variant="contained" disabled={!name.trim() || create.isPending} onClick={() => create.mutate()}>
          {create.isPending ? <LoadingState label="Creating workspace…" variant="compact" className="app-loading-button" /> : 'Create'}
        </Button></DialogActions>
    </Dialog>
    <Dialog open={!!deletingWorkspace} onClose={remove.isPending ? undefined : () => setDeletingWorkspace(null)} fullWidth maxWidth="xs">
      <DialogTitle>Delete workspace?</DialogTitle>
      <DialogContent>
        <Typography>
          Delete <strong>{deletingWorkspace?.label}</strong>? All workspace members will lose access, and its saved setup and API keys will be removed. Historical calls and usage records are retained.
        </Typography>
        {remove.isError && <Alert severity="error" sx={{ mt: 2 }}>{errorMessage(remove.error)}</Alert>}
      </DialogContent>
      <DialogActions>
        <Button onClick={() => setDeletingWorkspace(null)} disabled={remove.isPending}>Cancel</Button>
        <Button color="error" variant="contained" disabled={remove.isPending} onClick={() => deletingWorkspace && remove.mutate(deletingWorkspace.id)}>
          {remove.isPending ? <LoadingState label="Deleting workspace…" variant="compact" className="app-loading-button" /> : 'Delete workspace'}
        </Button>
      </DialogActions>
    </Dialog>
  </>;
}
type CopilotMessage = { role: 'copilot' | 'you'; text: string; action?: { label: string; page: Page } };
const copilotSuggestions = [
  'Create an agent', 'Connect a phone number', 'Review usage cost', 'Add a knowledge base',
];
function copilotResponse(prompt: string): Omit<CopilotMessage, 'role'> {
  const query = prompt.toLowerCase();
  if (/phone|number|telephony|vobiz|connection/.test(query)) return {
    text: 'Open Phone numbers to connect a provider. Purchased numbers appear in the table; choose Configure to set call direction and concurrency. Vobiz connections use your Auth ID and token.',
    action: { label: 'Open phone numbers', page: 'Phone numbers' },
  };
  if (/agent|post.call|voice assistant/.test(query)) return {
    text: 'Open Agents and choose Create agent. For telephony, select inbound, outbound, or both, then assign the phone number. Post-call settings can use knowledge bases, MCP servers, and a webhook.',
    action: { label: 'Open agents', page: 'Agents' },
  };
  if (/usage|cost|price|bill/.test(query)) return {
    text: 'Usage shows reported call and billable time, plus estimated telephony cost. Open Rates to set customer prices; stage costs appear when runtime usage data is available.',
    action: { label: 'Open usage', page: 'Usage' },
  };
  if (/outbound|bulk|csv|place a call/.test(query)) return {
    text: 'Open Outbound and choose Single call for one destination or Bulk calls to upload a CSV and dispatch multiple calls.',
    action: { label: 'Open outbound', page: 'Outbound' },
  };
  if (/knowledge|document|\bfile\b|\burl\b/.test(query)) return {
    text: 'Create a knowledge base, add files or URLs, then choose it in the agent’s live or post-call settings.',
    action: { label: 'Open knowledge base', page: 'Knowledge base' },
  };
  if (/mcp|tool calling|tools/.test(query)) return {
    text: 'Save a reusable MCP server, then select it in an agent’s Post-call settings to enable tool calling after each call.',
    action: { label: 'Open MCP servers', page: 'MCP servers' },
  };
  if (/websocket|web socket|browser connection/.test(query)) return {
    text: 'Create a WebSocket connection for your browser or mobile client, then select it when configuring a WebSocket agent.',
    action: { label: 'Open WebSocket', page: 'WebSocket' },
  };
  if (/workflow/.test(query)) return {
    text: 'The Workflows section is visible, but workflow creation and execution are not connected yet.',
    action: { label: 'Open workflows', page: 'Workflows' },
  };
  if (/call history|recent call|session/.test(query)) return {
    text: 'Call history lists recent sessions. Open a session to view its transcript, recording, and post-call analysis.',
    action: { label: 'Open call history', page: 'Call history' },
  };
  return {
    text: 'I can guide you through agents, phone numbers, outbound calls, usage, knowledge bases, MCP tools, and WebSocket connections. Try one of the suggestions below or ask about a specific setup.',
  };
}
function CopilotDrawer({ open, page, onClose, onNavigate }: {
  open: boolean; page: Page; onClose: () => void; onNavigate: (page: Page) => void;
}) {
  const [draft, setDraft] = useState('');
  const [floating, setFloating] = useState(() => {
    try { return localStorage.getItem('chiefvoice.copilotFloating') === 'true'; }
    catch { return false; }
  });
  const [floatingPosition, setFloatingPosition] = useState<{ left: number; top: number } | null>(null);
  const dragStart = useRef<{ pointerId: number; x: number; y: number; left: number; top: number; width: number; height: number } | null>(null);
  const [messages, setMessages] = useState<CopilotMessage[]>([
    { role: 'copilot', text: 'Hi! I can help you find your way around ChiefVoice and explain how to set things up.' },
  ]);
  useEffect(() => {
    try { localStorage.setItem('chiefvoice.copilotFloating', String(floating)); }
    catch { /* The display preference remains available for this session. */ }
  }, [floating]);
  const send = (value = draft) => {
    const text = value.trim();
    if (!text) return;
    setMessages(current => [...current, { role: 'you', text }, { role: 'copilot', ...copilotResponse(text) }]);
    setDraft('');
  };
  const beginDrag = (event: ReactPointerEvent<HTMLElement>) => {
    if (!floating || event.button !== 0 || (event.target as HTMLElement).closest('button')) return;
    const windowElement = event.currentTarget.closest('.copilot-floating-window');
    if (!(windowElement instanceof HTMLElement)) return;
    const bounds = windowElement.getBoundingClientRect();
    dragStart.current = { pointerId: event.pointerId, x: event.clientX, y: event.clientY,
      left: bounds.left, top: bounds.top, width: bounds.width, height: bounds.height };
    setFloatingPosition({ left: bounds.left, top: bounds.top });
    event.currentTarget.setPointerCapture(event.pointerId);
    event.preventDefault();
  };
  const moveDrag = (event: ReactPointerEvent<HTMLElement>) => {
    const start = dragStart.current;
    if (!start || start.pointerId !== event.pointerId) return;
    setFloatingPosition({
      left: Math.max(0, Math.min(window.innerWidth - start.width, start.left + event.clientX - start.x)),
      top: Math.max(0, Math.min(window.innerHeight - start.height, start.top + event.clientY - start.y)),
    });
  };
  const endDrag = (event: ReactPointerEvent<HTMLElement>) => {
    if (dragStart.current?.pointerId !== event.pointerId) return;
    dragStart.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
  };
  const panel = <div className="copilot-panel">
      <header className="copilot-header" onPointerDown={beginDrag} onPointerMove={moveDrag}
        onPointerUp={endDrag} onPointerCancel={endDrag}>
        <span className="copilot-mark"><Sparkles size={18} /></span>
        <div><strong>ChiefVoice Copilot</strong><small>{floating ? 'Drag header to move · ' : 'Workspace setup guide · '}{page}</small></div>
        <IconButton aria-label={floating ? 'Dock Copilot in side panel' : 'Make Copilot floating'}
          title={floating ? 'Dock Copilot in side panel' : 'Make Copilot floating'} onClick={() => setFloating(value => !value)}>
          {floating ? <Minimize2 size={17} /> : <Maximize2 size={17} />}
        </IconButton>
        <IconButton aria-label="Close Copilot" title="Close Copilot" onClick={onClose}><X size={18} /></IconButton>
      </header>
      <div className="copilot-conversation" aria-live="polite">
        {messages.map((message, index) => <div key={index} className={`copilot-message ${message.role}`}>
          <span className="copilot-message-label">{message.role === 'copilot' ? 'Copilot' : 'You'}</span>
          <Typography variant="body2">{message.text}</Typography>
          {message.action && <Button size="small" variant="outlined" onClick={() => { onNavigate(message.action!.page); onClose(); }}>
            {message.action.label}
          </Button>}
        </div>)}
        {messages.length === 1 && <div className="copilot-suggestions">
          <span>Suggested questions</span>
          {copilotSuggestions.map(suggestion => <button type="button" key={suggestion} onClick={() => send(suggestion)}>
            {suggestion}<ChevronRight size={15} />
          </button>)}
        </div>}
      </div>
      <form className="copilot-composer" onSubmit={event => { event.preventDefault(); send(); }}>
        <TextField fullWidth size="small" value={draft} onChange={event => setDraft(event.target.value)}
          placeholder="Ask about your workspace…" aria-label="Ask Copilot"
          slotProps={{ htmlInput: { maxLength: 1000 } }} />
        <IconButton type="submit" aria-label="Send to Copilot" disabled={!draft.trim()}><Send size={17} /></IconButton>
      </form>
    </div>;
  return <>
    <Drawer anchor="right" open={open && !floating} onClose={onClose} className="copilot-drawer"
      slotProps={{ paper: { className: 'copilot-paper' } }}>
      {panel}
    </Drawer>
    {open && floating && <section className="copilot-floating-window" role="dialog" aria-label="ChiefVoice Copilot"
      style={floatingPosition ? { left: floatingPosition.left, top: floatingPosition.top, right: 'auto', bottom: 'auto' } : undefined}>
      {panel}
    </section>}
  </>;
}
function DurationChart({ calls, loading = false }: { calls: Call[]; loading?: boolean }) {
  const samples = calls.filter(c => c.duration_seconds != null).slice(0, 12).reverse();
  const max = Math.max(1, ...samples.map(c => c.duration_seconds || 0));
  return <div className="duration-chart">
    <div className="chart-heading"><span>Recent call duration</span>{loading ? <Skeleton width={56} /> : <span>{samples.length ? 'Max ' + max + 's' : 'No samples'}</span>}</div>
    {loading ? <Skeleton className="overview-duration-skeleton" variant="rounded" height={96} /> : <div className="chart-plot" role="img" aria-label={samples.length
      ? 'Recent call durations in seconds, oldest to latest: ' + samples.map(c => c.duration_seconds).join(', ')
      : 'No completed calls to display'}>
      <div className="chart-grid" aria-hidden="true"><i /><i /><i /></div>
      {samples.length ? <div className="chart-bars" aria-hidden="true">{samples.map(c =>
        <Tooltip key={c.session_id} title={`${c.provider || c.channel} · ${duration(c.duration_seconds)} · ${c.answered_observed_at ? new Date(c.answered_observed_at).toLocaleString() : 'Start time unavailable'}`} arrow>
          <span tabIndex={0} aria-label={`${c.provider || c.channel} call, ${duration(c.duration_seconds)}`}
            style={{ height: Math.max(3, (c.duration_seconds || 0) / max * 100) + '%' }} />
        </Tooltip>)}</div>
        : <span className="chart-empty">No completed calls to display</span>}
    </div>}
    {!loading && samples.length > 0 && <div className="chart-axis"><span>Oldest</span><span>Latest</span></div>}
  </div>;
}
function Status({ value }: { value: string | null | undefined }) {
  const label = value || 'unknown';
  const tone = ['active', 'completed', 'ready', 'ended', 'answered'].includes(label) ? 'good'
    : ['failed', 'rejected', 'unavailable'].includes(label) ? 'bad' : 'neutral';
  return <span className={'status ' + tone}><i />{label.replaceAll('_', ' ')}</span>;
}
function Empty({ title, text }: { title: string; text: string }) {
  return <div className="empty"><div className="empty-icon"><Waves size={25} /></div>
    <Typography fontWeight={700}>{title}</Typography><Typography variant="body2" color="text.secondary">{text}</Typography></div>;
}
function DateText({ date }: { date: string | null }) {
  return <>{date ? new Date(date).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }) : '—'}</>;
}
function duration(seconds: number | null) {
  if (seconds == null) return '—';
  return Math.floor(seconds / 60) + 'm ' + String(seconds % 60).padStart(2, '0') + 's';
}
function CallTable({ calls, onSelect, scrollClassName, emptyTitle = 'No calls yet',
  emptyText = 'Completed and active sessions will appear here.', pagination, offset, limit, onPageChange, onLimitChange, loading = false }: {
  calls: Call[]; onSelect: (call: Call) => void; scrollClassName?: string; emptyTitle?: string; emptyText?: string;
  loading?: boolean;
  pagination?: PageInfo; offset?: number; limit?: number;
  onPageChange?: (offset: number) => void; onLimitChange?: (limit: number) => void;
}) {
  const [localPage, setLocalPage] = useState(0);
  const [localRowsPerPage, setLocalRowsPerPage] = useState(DEFAULT_TABLE_PAGE_SIZE);
  const rowsPerPage = pagination ? (limit || pagination.limit) : localRowsPerPage;
  const page = pagination ? Math.floor((offset || 0) / rowsPerPage) : localPage;
  const count = pagination?.total ?? calls.length;
  const lastPage = Math.max(0, Math.ceil(count / rowsPerPage) - 1);
  const visiblePage = Math.min(page, lastPage);
  const visibleCalls = pagination ? calls : calls.slice(visiblePage * rowsPerPage, visiblePage * rowsPerPage + rowsPerPage);
  return <div className="table-frame table-frame-data"><div className={'table-scroll table-data-scroll ' + (scrollClassName || '')}>
    <ResizableTable id="call-history" minWidth={680} columns={[
      { id: 'session', label: 'Session', width: 124, minWidth: 90 },
      { id: 'channel', label: 'Channel', width: 102, minWidth: 80 },
      { id: 'started', label: 'Started', width: 168, minWidth: 130 },
      { id: 'duration', label: 'Duration', width: 92, minWidth: 70 },
      { id: 'status', label: 'Status', width: 118, minWidth: 85 },
      { id: 'actions', label: <span className="sr-only">Actions</span>, width: 76, minWidth: 48 },
    ]}><tbody>{loading ? <TableSkeletonRows columns={6} rows={Math.min(rowsPerPage, 8)} /> : visibleCalls.length ? visibleCalls.map(call => <tr key={call.session_id} onClick={() => onSelect(call)} tabIndex={0}
    onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onSelect(call); } }}>
    <td><span className="session-id">{call.session_id.slice(0, 8)}</span></td>
    <td><span className="channel-label">{call.channel === 'telephony' ? <Phone size={14} /> : <Wifi size={14} />}
      {call.channel === 'telephony' ? (call.provider || 'Telephony') : call.channel}</span></td>
    <td><DateText date={call.answered_observed_at} /></td><td>{duration(call.duration_seconds ?? (call.observed_media_span_ms == null ? null : Math.round(call.observed_media_span_ms / 1000)))}</td>
    <td><Status value={call.outcome || call.state} /></td><td><ChevronRight size={16} /></td>
  </tr>) : <tr className="call-table-empty-row"><td colSpan={6}>
    <Empty title={emptyTitle} text={emptyText} />
  </td></tr>}</tbody></ResizableTable>
  </div>
    <TablePagination className="table-pagination" component="div" count={count} page={visiblePage}
      rowsPerPage={rowsPerPage} rowsPerPageOptions={[10, 25, 50, 100]} labelRowsPerPage="Limit:"
      onPageChange={(_, nextPage) => pagination ? onPageChange?.(nextPage * rowsPerPage) : setLocalPage(nextPage)}
      onRowsPerPageChange={event => {
        const nextLimit = Number(event.target.value);
        if (pagination) onLimitChange?.(nextLimit);
        else { setLocalRowsPerPage(nextLimit); setLocalPage(0); }
      }} />
  </div>;
}
function CallListToolbar({ eyebrow, title, search, onSearch, channel, onChannelChange, status, onStatusChange,
  onRefresh, onClearFilters }: {
  eyebrow: string; title: string; search: string; onSearch: (value: string) => void;
  channel: string; onChannelChange: (value: string) => void; status: string; onStatusChange: (value: string) => void;
  onRefresh: () => void; onClearFilters: () => void;
}) {
  const [filterAnchor, setFilterAnchor] = useState<HTMLElement | null>(null);
  const [actionsAnchor, setActionsAnchor] = useState<HTMLElement | null>(null);
  const channelOptions = [
    ['all', 'All channels'], ['telephony', 'Telephony'], ['web', 'WebSocket'], ['mobile', 'Mobile'],
  ];
  const statusOptions = [
    ['all', 'All statuses'], ['active', 'Active'], ['completed', 'Completed'], ['failed', 'Failed'],
  ];
  return <div className="call-list-controls">
    <div className="call-list-controls-title"><span className="eyebrow">{eyebrow}</span>
      <Typography component="h2">{title}</Typography></div>
    <TextField className="call-list-search" size="small" placeholder="Search sessions, channels, or status"
      value={search} onChange={event => onSearch(event.target.value)}
      slotProps={{ input: { startAdornment: <InputAdornment position="start"><Search size={17} /></InputAdornment> } }} />
    <IconButton className={'call-list-filter ' + (channel !== 'all' || status !== 'all' || filterAnchor ? 'active' : '')}
      aria-label={`Filter ${title.toLowerCase()}`} title={`Filter ${title.toLowerCase()}`}
      onClick={event => setFilterAnchor(event.currentTarget)}><Filter size={18} /></IconButton>
    <IconButton className="call-list-more" aria-label={`${title} options`} title={`${title} options`}
      onClick={event => setActionsAnchor(event.currentTarget)}><MoreVertical size={19} /></IconButton>
    <MuiMenu className="call-list-filter-menu" anchorEl={filterAnchor} open={Boolean(filterAnchor)} onClose={() => setFilterAnchor(null)}>
      <MenuItem disabled><Typography variant="caption">Channel</Typography></MenuItem>
      {channelOptions.map(([value, label]) => <MenuItem key={value} selected={channel === value}
        onClick={() => { onChannelChange(value); setFilterAnchor(null); }}>
        {label} {channel === value && <Check className="phone-filter-check" size={15} />}
      </MenuItem>)}
      <Divider />
      <MenuItem disabled><Typography variant="caption">Status</Typography></MenuItem>
      {statusOptions.map(([value, label]) => <MenuItem key={value} selected={status === value}
        onClick={() => { onStatusChange(value); setFilterAnchor(null); }}>
        {label} {status === value && <Check className="phone-filter-check" size={15} />}
      </MenuItem>)}
    </MuiMenu>
    <MuiMenu className="call-list-actions-menu" anchorEl={actionsAnchor} open={Boolean(actionsAnchor)} onClose={() => setActionsAnchor(null)}>
      <MenuItem onClick={() => { setActionsAnchor(null); onRefresh(); }}><RefreshCw size={16} /> Refresh list</MenuItem>
      <MenuItem disabled={!search && channel === 'all' && status === 'all'} onClick={() => {
        setActionsAnchor(null); onClearFilters();
      }}><X size={16} /> Clear filters</MenuItem>
    </MuiMenu>
  </div>;
}
function CapacityPanel({ routes, runtimeEnabled, loading = false }: { routes: Route[]; runtimeEnabled: boolean; loading?: boolean }) {
  return <Paper className="panel capacity-panel" elevation={0}>
    <div className="panel-heading"><div><div className="eyebrow">Resource monitor</div><h3>Call capacity</h3></div><div className="small-icon"><Activity size={18} /></div></div>
    {loading ? <div className="overview-capacity-skeleton">{[0, 1].map(index => <div key={index}>
      <Skeleton width="46%" /><Skeleton width="72%" height={11} />
    </div>)}</div> : routes.length ? routes.map((route, i) => {
      const limit = typeof route.customer.limit === 'number' ? route.customer.limit : null;
      const percent = limit ? Math.min(100, route.customer.used / limit * 100) : 0;
      return <div className="capacity-row" key={i}><div className="capacity-label"><span>{route.channel === 'telephony' ? 'Telephony' : 'Direct WebSocket'}</span>
        <strong>{runtimeEnabled ? `${route.available} available` : 'Unavailable'}</strong></div>
        {runtimeEnabled && limit !== null && <LinearProgress variant="determinate" value={percent} />}
        <div className="capacity-caption">{runtimeEnabled
          ? `${route.customer.used} in use · ${limit ?? route.customer.limit} customer limit`
          : 'No speech runtime is configured. Live calls are disabled.'}{route.number_id ? ' · ' + route.number_id : ''}</div></div>;
    }) : <Typography variant="body2" color="text.secondary">Capacity data is unavailable.</Typography>}
  </Paper>;
}
type OverviewSegment = { label: string; count: number; tone: 'inbound' | 'outbound' | 'direct' | 'completed' | 'active' | 'failed' | 'other' };
function OverviewDonut({ total, segments }: { total: number; segments: OverviewSegment[] }) {
  const radius = 43;
  const circumference = 2 * Math.PI * radius;
  let offset = 0;
  return <Paper className="panel overview-chart-card overview-donut-card" elevation={0}>
    <div className="overview-widget-heading"><div><div className="eyebrow">Call mix</div><h3>By direction</h3></div></div>
    <div className="overview-donut-layout">
      <svg className="overview-donut" viewBox="0 0 120 120" role="img"
        aria-label={`Call direction mix: ${segments.map(segment => `${segment.label} ${segment.count}`).join(', ')}`}>
        <circle className="overview-donut-track" cx="60" cy="60" r={radius} />
        {total > 0 && segments.map(segment => {
          const length = segment.count / total * circumference;
          const currentOffset = offset;
          offset += length;
          return segment.count > 0 ? <Tooltip key={segment.label} title={`${segment.label}: ${segment.count} calls`} arrow>
            <circle className={`overview-donut-segment ${segment.tone}`} cx="60" cy="60" r={radius}
              strokeDasharray={`${length} ${circumference}`} strokeDashoffset={-currentOffset} />
          </Tooltip> : null;
        })}
        <text className="overview-donut-value" x="60" y="57" textAnchor="middle">{total}</text>
        <text className="overview-donut-caption" x="60" y="73" textAnchor="middle">calls</text>
      </svg>
      <div className="overview-chart-legend">
        {segments.map(segment => <Tooltip key={segment.label} title={`${segment.count} ${segment.label.toLowerCase()} calls`} arrow><div className="overview-legend-row" tabIndex={0}>
          <span className={`overview-legend-dot ${segment.tone}`} />
          <span>{segment.label}</span><strong>{segment.count}</strong>
        </div></Tooltip>)}
      </div>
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
  const top = 14;
  const bottom = 100;
  const points = days.map((day, index) => ({
    x: 20 + index * 48,
    y: bottom - day.count / Math.max(1, ...days.map(item => item.count)) * (bottom - top),
  }));
  return <Paper className="panel overview-chart-card overview-line-card" elevation={0}>
    <div className="overview-widget-heading"><div><div className="eyebrow">Recent activity</div><h3>Call volume</h3></div>
      <span className="overview-chart-caption">7 days</span></div>
    <svg className="overview-line-chart" viewBox="0 0 340 126" role="img" aria-label={days.length
      ? `Daily call volume for the seven days ending ${days[6].date.toLocaleDateString()}: ${days.map(day => day.count).join(', ')}`
      : 'No timestamped calls to chart'}>
      {[14, 57, 100].map(y => <line key={y} className="overview-line-grid" x1="20" x2="308" y1={y} y2={y} />)}
      {points.length > 1 && <polyline className="overview-line-path" points={points.map(point => `${point.x},${point.y}`).join(' ')} />}
      {points.map((point, index) => <Tooltip key={index} title={`${days[index].date.toLocaleDateString()}: ${days[index].count} calls`} arrow>
        <circle className="overview-line-point" cx={point.x} cy={point.y} r="4" tabIndex={0}
          aria-label={`${days[index].date.toLocaleDateString()}: ${days[index].count} calls`} />
      </Tooltip>)}
      {days.length > 0 && <>
        <text className="overview-line-label" x="20" y="120" textAnchor="start">{days[0].date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}</text>
        <text className="overview-line-label" x="308" y="120" textAnchor="end">{days[6].date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}</text>
      </>}
    </svg>
  </Paper>;
}
function OverviewScatter({ calls }: { calls: Call[] }) {
  const samples = calls.filter(call => call.duration_seconds != null && call.answered_observed_at)
    .slice(0, 24).reverse();
  const times = samples.map(call => Date.parse(call.answered_observed_at!));
  const durations = samples.map(call => call.duration_seconds || 0);
  const minTime = times.length ? Math.min(...times) : 0;
  const maxTime = Math.max(...times, minTime + 1);
  const maxDuration = Math.max(1, ...durations);
  return <Paper className="panel overview-chart-card overview-scatter-card" elevation={0}>
    <div className="overview-widget-heading"><div><div className="eyebrow">Call performance</div><h3>Duration by start time</h3></div>
      <span className="overview-chart-caption">Recent calls</span></div>
    <svg className="overview-scatter-chart" viewBox="0 0 340 126" role="img"
      aria-label="Recent call duration by start time; hover or focus a point for call details">
      {[14, 57, 100].map(y => <line key={y} className="overview-line-grid" x1="20" x2="308" y1={y} y2={y} />)}
      {samples.map((call, index) => {
        const x = 20 + (times[index] - minTime) / (maxTime - minTime) * 288;
        const y = 100 - durations[index] / maxDuration * 86;
        const label = `${call.provider || call.channel} · ${duration(call.duration_seconds)} · ${new Date(call.answered_observed_at!).toLocaleString()}`;
        return <Tooltip key={call.session_id} title={label} arrow>
          <circle className={`overview-scatter-point ${call.direction}`} cx={x} cy={y} r="4.2" tabIndex={0} aria-label={label} />
        </Tooltip>;
      })}
      {!samples.length && <text className="overview-scatter-empty" x="164" y="66" textAnchor="middle">No completed calls to chart</text>}
      {samples.length > 0 && <>
        <text className="overview-line-label" x="20" y="120" textAnchor="start">Earlier</text>
        <text className="overview-line-label" x="308" y="120" textAnchor="end">Later</text>
      </>}
    </svg>
  </Paper>;
}
function OverviewStackedBar({ total, segments }: { total: number; segments: OverviewSegment[] }) {
  return <Paper className="panel overview-chart-card overview-outcome-card" elevation={0}>
    <div className="overview-widget-heading"><div><div className="eyebrow">Latest {total} sessions</div><h3>Call outcomes</h3></div>
      <span className="overview-widget-total">{total}</span></div>
    <div className="overview-stacked-bar" role="img" aria-label={`Call outcomes: ${segments.map(segment => `${segment.label} ${segment.count}`).join(', ')}`}>
      {segments.map(segment => segment.count > 0 && total > 0 ? <Tooltip key={segment.label} title={`${segment.label}: ${segment.count} calls (${Math.round(segment.count / total * 100)}%)`} arrow>
        <span className={segment.tone} tabIndex={0} style={{ width: `${segment.count / total * 100}%` }} />
      </Tooltip> : null)}
    </div>
    <div className="overview-stacked-legend">
      {segments.map(segment => <div className="overview-legend-row" key={segment.label}>
        <span className={`overview-legend-dot ${segment.tone}`} /><span>{segment.label}</span><strong>{segment.count}</strong>
      </div>)}
    </div>
  </Paper>;
}
function OverviewPlanCard({ plan, loading, onOpenSettings }: {
  plan?: WorkspaceSubscriptionPlan; loading: boolean; onOpenSettings: () => void;
}) {
  const concurrencyPercent = plan?.concurrent_calls
    ? Math.min(100, plan.open_calls / plan.concurrent_calls * 100) : 0;
  const ratePercent = plan?.call_starts_per_minute
    ? Math.min(100, plan.call_starts_this_minute / plan.call_starts_per_minute * 100) : 0;
  return <Paper className="panel overview-plan-card" elevation={0}>
    <div className="overview-widget-heading"><div><div className="eyebrow">Account plan</div><h3>Subscription & call limits</h3></div>
      <Button size="small" onClick={onOpenSettings}>Plan details <ChevronRight size={15} /></Button></div>
    {loading ? <div className="overview-plan-skeleton"><Skeleton width="32%" /><Skeleton variant="rounded" height={55} /></div>
      : plan ? <>
        <div className="overview-plan-title"><strong>{plan.label}</strong><span>{plan.assignment_source === 'subscription' ? 'Subscription entitlement'
          : plan.assignment_source === 'manual' ? 'Assigned by your provider' : 'Default account plan'}</span></div>
        <div className="overview-plan-limits">
          <Tooltip title={`${plan.open_calls} active calls out of ${plan.concurrent_calls} concurrent calls allowed`} arrow>
            <div tabIndex={0}><div><span>Concurrent calls</span><strong>{plan.open_calls} / {plan.concurrent_calls}</strong></div>
              <LinearProgress variant="determinate" value={concurrencyPercent} /></div>
          </Tooltip>
          <Tooltip title={`${plan.call_starts_this_minute} new call starts in the rolling 60-second window; plan allows ${plan.call_starts_per_minute}`} arrow>
            <div tabIndex={0}><div><span>Call starts / minute</span><strong>{plan.call_starts_this_minute} / {plan.call_starts_per_minute}</strong></div>
              <LinearProgress variant="determinate" value={ratePercent} /></div>
          </Tooltip>
        </div>
      </> : <Typography variant="body2" color="text.secondary">Plan details are unavailable.</Typography>}
  </Paper>;
}
function OverviewBillingCard({ credits, loading, visible, onOpenUsage }: {
  credits?: WorkspaceCredits; loading: boolean; visible: boolean; onOpenUsage: () => void;
}) {
  if (!visible) return null;
  const currency = credits?.currency || 'USD';
  const allocated = credits?.allocated || 0;
  const used = credits?.used || 0;
  const balance = credits?.balance || 0;
  const usedPercent = allocated > 0 ? Math.min(100, used / allocated * 100) : 0;
  const money = (value: number, currencyCode = currency) => {
    try { return new Intl.NumberFormat(undefined, { style: 'currency', currency: currencyCode }).format(value); }
    catch { return `${currencyCode} ${value.toFixed(2)}`; }
  };
  const recentEntries = credits?.entries.slice(0, 4) || [];
  return <Paper className="panel overview-billing-card" elevation={0}>
    <div className="overview-widget-heading">
      <div><div className="eyebrow">Billing</div><h3>Credit overview</h3></div>
      <Button size="small" onClick={onOpenUsage}>View usage <ChevronRight size={15} /></Button>
    </div>
    {loading ? <div className="overview-billing-skeleton"><Skeleton width="34%" /><Skeleton variant="rounded" height={46} /><Skeleton variant="rounded" height={10} /></div>
      : credits ? <>
        <div className="overview-billing-totals">
          <Tooltip title="Credits currently available to this workspace" arrow>
          <div className="overview-billing-balance" tabIndex={0}><small>Available</small><strong>{money(balance)}</strong><span>Current balance</span></div>
          </Tooltip>
          <div className="overview-billing-stats">
            <Tooltip title={`Total credits allocated in ${currency}`} arrow>
              <div tabIndex={0}><small>Allocated</small><strong>{money(allocated)}</strong></div>
            </Tooltip>
            <Tooltip title="Metered credit usage recorded so far" arrow>
              <div tabIndex={0}><small>Used</small><strong>{money(used)}</strong></div>
            </Tooltip>
          </div>
        </div>
        <Tooltip title={`${money(used)} used from ${money(allocated)} allocated`} arrow>
          <div className="overview-billing-meter" role="img" tabIndex={0}
            aria-label={`${usedPercent.toFixed(0)} percent of allocated credits used`}>
            <span style={{ width: `${usedPercent}%` }} />
          </div>
        </Tooltip>
        <div className="overview-billing-activity-heading"><strong>Recent billing activity</strong><small>Latest ledger entries</small></div>
        {recentEntries.length ? <div className="overview-billing-activity">
          {recentEntries.map(entry => {
            const amount = Number(entry.amount) || 0;
            const label = entry.entry_type === 'usage' ? 'Usage' : entry.entry_type === 'grant' ? 'Credit added' : 'Adjustment';
            const signed = `${amount < 0 ? '−' : '+'}${money(Math.abs(amount), entry.currency)}`;
            return <Tooltip key={entry.entry_id} title={`${entry.source} · ${entry.description}`} arrow>
              <div className="overview-billing-entry" tabIndex={0}>
                <span className={`overview-billing-entry-mark ${entry.entry_type}`}><CircleDollarSign size={15} /></span>
                <span className="overview-billing-entry-copy"><strong>{label}</strong><small>{new Date(entry.created_at).toLocaleDateString()}</small></span>
                <strong className={amount < 0 ? 'debit' : 'credit'}>{signed}</strong>
              </div>
            </Tooltip>;
          })}
        </div> : <div className="overview-billing-empty">No billing activity has been recorded yet.</div>}
      </> : <div className="overview-billing-unavailable">Billing information is unavailable right now.</div>}
  </Paper>;
}
function Overview({ calls, routes, connected, recording, runtimeEnabled, navigate, select, credits, showBilling, plan, planLoading, dateRange, billingLoading = false, loading = false }: {
  calls: Call[]; routes: Route[]; connected: boolean; recording?: string; runtimeEnabled: boolean; loading?: boolean;
  dateRange: DateRange;
  credits?: WorkspaceCredits; showBilling: boolean; plan?: WorkspaceSubscriptionPlan; planLoading: boolean; billingLoading?: boolean;
  navigate: (p: Destination) => void; select: (c: Call) => void;
}) {
  const finished = calls.filter(c => c.duration_seconds != null);
  const avg = finished.length ? Math.round(finished.reduce((n, c) => n + (c.duration_seconds || 0), 0) / finished.length) : null;
  const active = calls.filter(c => ['active', 'answered'].includes(c.state)).length;
  const directions: OverviewSegment[] = [
    { label: 'Inbound', tone: 'inbound', count: calls.filter(call => call.direction === 'inbound').length },
    { label: 'Outbound', tone: 'outbound', count: calls.filter(call => call.direction === 'outbound').length },
    { label: 'Direct WebSocket', tone: 'direct', count: calls.filter(call => call.direction === 'direct').length },
  ];
  const outcomeFor = (call: Call) => (call.outcome || call.state).toLowerCase().replaceAll('-', '_').replaceAll(' ', '_');
  const isCompleted = (value: string) => ['completed', 'ended', 'success', 'successful'].includes(value);
  const isActive = (value: string) => ['active', 'answered', 'ringing', 'queued', 'initiated'].includes(value);
  const isFailed = (value: string) => /fail|reject|unavailable|timeout|no_answer|busy|declin/.test(value);
  const outcomes: OverviewSegment[] = [
    { label: 'Completed', tone: 'completed', count: calls.filter(call => isCompleted(outcomeFor(call))).length },
    { label: 'Active', tone: 'active', count: calls.filter(call => isActive(outcomeFor(call))).length },
    { label: 'Failed', tone: 'failed', count: calls.filter(call => isFailed(outcomeFor(call))).length },
    { label: 'Other', tone: 'other', count: calls.filter(call => {
      const value = outcomeFor(call);
      return !isCompleted(value) && !isActive(value) && !isFailed(value);
    }).length },
  ];
  const metrics = [
    { label: 'Recent sessions', value: String(calls.length), note: `${new Date(`${dateRange.from}T00:00:00`).toLocaleDateString()} – ${new Date(`${dateRange.to}T00:00:00`).toLocaleDateString()}` },
    { label: 'Capacity in use', value: routes.length ? String(routes[0].customer.used) : '—', note: 'Shared account allowance' },
    { label: 'Avg. call duration', value: duration(avg), note: 'Reported call durations' },
    { label: 'Recording mode', value: recording ? (recording === 'provider' ? 'Provider' : recording[0].toUpperCase() + recording.slice(1)) : '—', note: 'Telephony default' },
  ];
  return <div className="overview-page">
    {!loading && connected && !runtimeEnabled && <Alert severity="warning" sx={{ mb: 2 }}>
      Live browser and phone sessions are disabled because this environment has no hosted speech runtime. Configure a reachable WebSocket runtime and set its call capacity above zero to enable agent testing.
    </Alert>}
    <section className="hero" aria-label="Session monitor"><div className="hero-copy">
      {loading ? <div className="overview-hero-skeleton"><Skeleton width="34%" /><Skeleton variant="text" width="72%" height={42} />
        <Skeleton width="88%" /><Skeleton variant="rounded" width={170} height={38} /></div> : <>
      <div className="hero-kicker"><span className="live-dot" /> {connected
        ? runtimeEnabled ? 'API connected' : 'API connected · live voice unavailable'
        : 'API unavailable'}</div>
      <h2>Session monitor</h2>
      <p>{connected ? runtimeEnabled
        ? `${active} active ${active === 1 ? 'session' : 'sessions'} in the selected date range`
        : 'The API is connected, but live voice is disabled until a speech runtime is configured.'
        : 'Connect the API to view session activity'}</p>
      <div className="hero-actions"><Button variant="contained" onClick={() => navigate('Voice studio')} startIcon={<Mic size={17} />}>Open voice studio</Button>
        <Button className="hero-secondary" onClick={() => navigate('Call history')}>Call history <ChevronRight size={16} /></Button></div>
      </>}
    </div><DurationChart calls={calls} loading={loading} /></section>
    <section className="metrics">{metrics.map(({ label, value, note }) =>
      <Paper className="metric" key={label} elevation={0}>{loading ? <div className="overview-metric-skeleton"><Skeleton width="58%" /><Skeleton variant="text" width="72%" height={42} /><Skeleton width="45%" /></div> : <>
        <div className="metric-top">{label}</div><div className="metric-value">{value}</div><div className="metric-note">{note}</div></>}</Paper>)}</section>
    <OverviewBillingCard credits={credits} loading={billingLoading} visible={showBilling}
      onOpenUsage={() => navigate('Usage')} />
    <OverviewPlanCard plan={plan} loading={planLoading} onOpenSettings={() => navigate('Settings')} />
    <section className="overview-widgets" aria-label="Call analytics">
      {loading ? [0, 1, 2, 3].map(index => <Paper className="panel overview-chart-card overview-loading-chart" key={index} elevation={0}>
        <Skeleton width="35%" /><Skeleton width="48%" height={27} /><Skeleton variant="rounded" height={124} />
      </Paper>) : <>
        <OverviewDonut total={calls.length} segments={directions} />
        <OverviewLine calls={calls} />
        <OverviewStackedBar total={calls.length} segments={outcomes} />
        <OverviewScatter calls={calls} />
      </>}
    </section>
    <div className="overview-grid"><Paper className="panel table-panel" elevation={0}>
      <div className="panel-heading"><div><div className="eyebrow">Session activity</div><h3>Recent calls</h3></div>
        <Button size="small" onClick={() => navigate('Call history')}>View all <ChevronRight size={16} /></Button></div>
      <CallTable calls={calls} onSelect={select} loading={loading} />
    </Paper><CapacityPanel routes={routes} runtimeEnabled={runtimeEnabled} loading={loading} /></div>
  </div>;
}

type OutboundCallType = 'single' | 'bulk';
const MAX_OUTBOUND_DESTINATIONS = 1000;

function normalizeOutboundDestination(value: string): string | null {
  const compact = value.trim().replace(/[\s().-]/g, '');
  if (!/^\+?[1-9]\d{1,14}$/.test(compact)) return null;
  return compact.startsWith('+') ? compact : `+${compact}`;
}

function csvCells(line: string): string[] {
  const cells: string[] = [];
  let cell = '';
  let quoted = false;
  for (let index = 0; index < line.length; index += 1) {
    const char = line[index];
    if (char === '"' && quoted && line[index + 1] === '"') { cell += '"'; index += 1; }
    else if (char === '"') quoted = !quoted;
    else if (char === ',' && !quoted) { cells.push(cell.trim()); cell = ''; }
    else cell += char;
  }
  cells.push(cell.trim());
  return cells;
}

function parseOutboundDestinations(value: string, csv: boolean) {
  const rows = value.split(/\r?\n/).filter(line => line.trim());
  let candidates: string[];
  if (csv) {
    const cells = rows.map(csvCells);
    const headers = (cells[0] || []).map(cell => cell.trim().toLowerCase().replace(/[\s-]+/g, '_'));
    const phoneColumn = headers.findIndex(header => ['phone', 'phone_number', 'mobile', 'mobile_number', 'destination', 'to', 'number', 'telephone'].includes(header));
    const firstRowIsHeader = phoneColumn >= 0;
    const column = firstRowIsHeader ? phoneColumn : 0;
    candidates = firstRowIsHeader
      ? cells.slice(1).map(row => row[column] || '').filter(Boolean)
      : cells.flat().filter(Boolean);
  } else {
    candidates = rows.flatMap(line => line.split(/[\s,;\t]+/).filter(Boolean));
  }
  const destinations: string[] = [];
  let invalid = 0;
  let duplicates = 0;
  const seen = new Set<string>();
  for (const candidate of candidates) {
    const normalized = normalizeOutboundDestination(candidate);
    if (!normalized) { invalid += 1; continue; }
    if (seen.has(normalized)) { duplicates += 1; continue; }
    seen.add(normalized);
    destinations.push(normalized);
  }
  return { destinations, invalid, duplicates };
}

function OutboundPage({ routes, readOnly = false }: { routes: Route[]; readOnly?: boolean }) {
  const notify = useToast();
  const agentsQuery = useQuery({ queryKey: ['agents'], queryFn: getAgents });
  const numbers = routes.filter(r => r.number_id && r.direction !== 'inbound');
  const [number, setNumber] = useState('');
  const [agentId, setAgentId] = useState('');
  const [promptValues, setPromptValues] = useState<Record<string, string>>({});
  const [callType, setCallType] = useState<OutboundCallType>('single');
  const [singleDestination, setSingleDestination] = useState('');
  const [bulkDestinations, setBulkDestinations] = useState('');
  const [bulkIsCsv, setBulkIsCsv] = useState(false);
  const [bulkFileName, setBulkFileName] = useState('');
  const [mode, setMode] = useState('queue');
  const [batch, setBatch] = useState<Outbound | null>(null);
  const [error, setError] = useState('');
  const outboundAttempt = useRef<{ signature: string; idempotencyKey: string } | null>(null);
  const chosen = number || numbers[0]?.number_id || '';
  const parsedBulk = useMemo(() => parseOutboundDestinations(bulkDestinations, bulkIsCsv), [bulkDestinations, bulkIsCsv]);
  const singleNormalized = normalizeOutboundDestination(singleDestination);
  const eligibleAgents = (agentsQuery.data?.agents || []).filter((agent: AgentProfile) =>
    agent.connection_type === 'telephony' && agent.outbound_number_id === chosen);
  const chosenAgentId = eligibleAgents.some(agent => agent.id === agentId) ? agentId : '';
  const chosenAgent = eligibleAgents.find(agent => agent.id === chosenAgentId);
  const variableNames = promptVariableNames(chosenAgent?.live_prompt,
    chosenAgent?.post_call_enabled ? chosenAgent.post_call_prompt : '');
  const variablesReady = variableNames.every(name => promptValues[name]?.trim());
  useEffect(() => setPromptValues({}), [chosenAgentId]);
  const callDestinations = callType === 'single'
    ? (singleNormalized ? [singleNormalized] : []) : parsedBulk.destinations;
  const bulkInvalid = callType === 'bulk' && (parsedBulk.invalid > 0 || callDestinations.length > MAX_OUTBOUND_DESTINATIONS);
  async function loadContactFile(file?: File) {
    if (!file) return;
    if (!/\.(csv|txt)$/i.test(file.name)) { notify('Choose a CSV or text file.', 'error'); return; }
    if (file.size > 2 * 1024 * 1024) { notify('The contact file must be 2 MB or smaller.', 'error'); return; }
    try {
      setBulkDestinations(await file.text());
      setBulkIsCsv(/\.csv$/i.test(file.name));
      setBulkFileName(file.name);
      setError('');
    } catch {
      notify('Could not read that contact file.', 'error');
    }
  }
  const submit = useMutation({ mutationFn: async () => {
    const body = { number_id: chosen, agent_id: chosenAgentId,
      destinations: callDestinations, mode, prompt_variables: promptValues };
    const signature = JSON.stringify(body);
    let attempt = outboundAttempt.current;
    if (!attempt || attempt.signature !== signature) {
      attempt = { signature, idempotencyKey: crypto.randomUUID() };
      outboundAttempt.current = attempt;
    }
    return (await api.post<Outbound>(customerPath + '/outbound', body, {
      headers: { 'Idempotency-Key': attempt.idempotencyKey },
    })).data;
  }, onSuccess: data => {
    outboundAttempt.current = null;
    setBatch(data); setError(''); notify(callType === 'single' ? 'Outbound call submitted.' : 'Bulk call batch submitted.', 'success');
  },
    onError: e => { setError(errorMessage(e)); notify(errorMessage(e), 'error'); } });
  const refresh = useMutation({ mutationFn: async () => (await api.get<Outbound>(customerPath + '/outbound/' + batch?.batch_id)).data,
    onSuccess: setBatch, onError: e => { setError(errorMessage(e)); notify(errorMessage(e), 'error'); } });
  return <div className="form-grid"><Paper className="panel form-panel outbound-form-panel" elevation={0}>
    <div className="eyebrow">Telephony</div><h3>Outbound calls</h3>
    <Stack spacing={2.2} sx={{ mt: 3 }}>
      <div className="outbound-call-types" role="group" aria-label="Outbound call type">
        <Button variant={callType === 'single' ? 'contained' : 'outlined'} startIcon={<PhoneCall size={16} />}
          onClick={() => setCallType('single')}>Single call</Button>
        <Button variant={callType === 'bulk' ? 'contained' : 'outlined'} startIcon={<FileSpreadsheet size={16} />}
          onClick={() => setCallType('bulk')}>Bulk calls</Button>
      </div>
      <Typography variant="body2" color="text.secondary">
        {callType === 'single' ? 'Place one call to a single destination.' : 'Upload a CSV or text file, or paste a list of contacts, to start a bulk call batch.'}
      </Typography>
      <TextField select label="Phone number" value={chosen} onChange={e => { setNumber(e.target.value); setAgentId(''); }} disabled={readOnly || !numbers.length}>
        {!numbers.length && <MenuItem value="">No number configured</MenuItem>}
        {numbers.map(r => <MenuItem key={r.number_id!} value={r.number_id!}>{r.number || r.number_id}</MenuItem>)}
      </TextField>
      {agentsQuery.isError ? <Alert severity="error">Could not load outbound agents: {errorMessage(agentsQuery.error)}</Alert>
        : eligibleAgents.length > 0 ? <TextField select required label="Agent" value={chosenAgentId}
        onChange={event => setAgentId(event.target.value)} disabled={readOnly}>
        <MenuItem value="" disabled>Select an agent for this call</MenuItem>
        {eligibleAgents.map(agent => <MenuItem key={agent.id} value={agent.id}>{agent.name}</MenuItem>)}
      </TextField> : agentsQuery.isPending ? <LoadingState label="Loading agents…" variant="compact" />
        : <Alert severity="warning">No outbound agent is assigned to this phone number. Assign an agent to this number before placing a call.</Alert>}
      <PromptVariableFields names={variableNames} values={promptValues}
        onChange={(name, value) => setPromptValues(current => ({ ...current, [name]: value }))} disabled={readOnly} title="Call variables" />
      {callType === 'single' ? <TextField label="Destination phone number" type="tel" placeholder="+14155550123"
        disabled={readOnly} value={singleDestination} onChange={e => setSingleDestination(e.target.value)}
        error={!!singleDestination && !singleNormalized} helperText="Use an international phone number in E.164 format." /> : <>
        <Button component="label" variant="outlined" startIcon={<FileSpreadsheet size={16} />} disabled={readOnly}>
          {bulkFileName ? `Replace ${bulkFileName}` : 'Upload CSV or text file'}
          <input hidden type="file" accept=".csv,.txt,text/csv,text/plain"
            onChange={event => { void loadContactFile(event.target.files?.[0]); event.target.value = ''; }} />
        </Button>
        <TextField label="Contacts" multiline minRows={5} disabled={readOnly} value={bulkDestinations}
          onChange={e => { setBulkDestinations(e.target.value); setBulkIsCsv(false); setBulkFileName(''); }}
          helperText="Paste one number per line or comma-separated. CSV files may use a phone, mobile, number, or destination column." />
        <Typography variant="caption" color={bulkInvalid ? 'error' : 'text.secondary'}>
          {parsedBulk.destinations.length} valid {parsedBulk.destinations.length === 1 ? 'number' : 'numbers'} ready
          {parsedBulk.invalid ? ` · ${parsedBulk.invalid} invalid entries` : ''}
          {parsedBulk.duplicates ? ` · ${parsedBulk.duplicates} duplicates skipped` : ''}
          {parsedBulk.destinations.length > MAX_OUTBOUND_DESTINATIONS ? ` · limit ${MAX_OUTBOUND_DESTINATIONS}` : ''}
        </Typography>
      </>}
      <TextField select label="Capacity handling" value={mode} disabled={readOnly} onChange={e => setMode(e.target.value)}>
        <MenuItem value="queue">Queue until capacity is available</MenuItem><MenuItem value="immediate">Immediate</MenuItem>
      </TextField>
      <Button variant="contained" startIcon={<Send size={16} />} disabled={readOnly || !chosen || !chosenAgentId || !callDestinations.length || bulkInvalid || !variablesReady || agentsQuery.isPending || agentsQuery.isError || submit.isPending}
        onClick={() => submit.mutate()}>{submit.isPending ? <LoadingState label="Submitting…" variant="compact" className="app-loading-button" /> : callType === 'single' ? 'Place call' : `Start bulk call · ${callDestinations.length}`}</Button>
      {error && <Alert severity="error">{error}</Alert>}
    </Stack></Paper>
    <Paper className="panel form-panel outbound-status-panel" elevation={0}><div className="eyebrow">Dispatch</div><h3>{callType === 'single' ? 'Call status' : 'Bulk batch status'}</h3>
      {batch ? <><Typography variant="body2" sx={{ my: 2, overflowWrap: 'anywhere' }}>{batch.batch_id}</Typography>
        <Status value={batch.status} />{batch.jobs.map(j => <div className="job-row" key={j.job_id}><span>{j.destination}</span><Status value={j.status} /></div>)}
        <Button sx={{ mt: 2 }} onClick={() => refresh.mutate()} startIcon={<RefreshCw size={15} />}>Refresh status</Button></>
        : <Empty title="No batch selected" text="Submit a batch to see its dispatch status." />}
    </Paper></div>;
}

function CallDetail({ call, close }: { call: Call; close: () => void }) {
  const path = customerPath + '/calls/' + call.session_id;
  const aiUsage = call.ai_usage;
  const aiCurrency = aiUsage?.currency || 'USD';
  const aiMoney = (value: number | null | undefined) => {
    if (value == null) return 'Rate not set';
    try { return new Intl.NumberFormat(undefined, { style: 'currency', currency: aiCurrency }).format(value); }
    catch { return `${aiCurrency} ${value.toFixed(4)}`; }
  };
  const transcript = useQuery({ queryKey: ['transcript', call.session_id], queryFn: async () => (await api.get(path + '/transcript')).data });
  const [showAllTranscript, setShowAllTranscript] = useState(false);
  useEffect(() => setShowAllTranscript(false), [call.session_id]);
  const transcriptEntries = transcript.data?.entries ?? [];
  const transcriptPreviewLimit = 5;
  const visibleTranscriptEntries = showAllTranscript
    ? transcriptEntries
    : transcriptEntries.slice(0, transcriptPreviewLimit);
  const analysis = useQuery({ queryKey: ['analysis', call.session_id], queryFn: async () => (await api.get(path + '/postcall')).data,
    staleTime: PAGE_REFRESH_WINDOW_MS, refetchOnMount: false });
  return <Paper className="panel form-panel call-detail-panel" elevation={0}><div className="panel-heading"><div><div className="eyebrow">SESSION DETAIL</div><h3>{call.session_id.slice(0, 12)}</h3></div>
    <Button onClick={close}>Close</Button></div>
    <div className="detail-grid">{[
      ['Status', <Status value={call.outcome || call.state} />], ['Channel', call.channel],
      ['Call duration', duration(call.duration_seconds)],
      ...(call.channel === 'telephony' ? [['Telephony billable duration', duration(call.platform_billable_seconds ?? call.bill_duration_seconds)] as [string, string]] : []),
      ['Recording', call.recording.mode + ' · ' + call.recording.status],
    ].map(([label, value], i) => <div key={i}><small>{label}</small><strong>{value}</strong></div>)}</div>
    <Divider sx={{ my: 2 }} />
    <Typography fontWeight={700}>AI stage usage</Typography>
    {aiUsage?.breakdown.length ? <>
      <div className="detail-grid ai-usage-detail-grid" style={{ marginTop: 14 }}>
        <div><small>STT audio</small><strong>{duration(aiUsage.stt.audio_seconds)}</strong></div>
        <div><small>TTS characters</small><strong>{aiUsage.tts.characters.toLocaleString()}</strong></div>
        <div><small>LLM input tokens</small><strong>{aiUsage.llm.input_tokens?.toLocaleString() ?? 'Unavailable'}</strong></div>
        <div><small>LLM output tokens</small><strong>{aiUsage.llm.output_tokens?.toLocaleString() ?? 'Unavailable'}</strong></div>
        <div><small>AI provider cost</small><strong>{aiMoney(aiUsage.provider_cost)}</strong></div>
        <div><small>Configured customer price</small><strong>{aiMoney(aiUsage.customer_price)}</strong></div>
      </div>
      <div className="ai-usage-breakdown">{aiUsage.breakdown.map((entry, index) => <div key={`${entry.category}-${entry.provider_id}-${entry.model_id}-${entry.metric}-${index}`}>
        <span><strong>{entry.category.toUpperCase()}</strong> · {entry.provider_id} · {entry.model_id}</span>
        <small>{entry.customer_unit?.startsWith('call_') && (entry.customer_quantity || 0) > 0
          ? `${Math.round(entry.customer_quantity || 0)} active call seconds billed`
          : entry.metric.endsWith('_unavailable') ? 'Provider usage unavailable'
          : entry.metric === 'audio_minute' ? `${Math.round(entry.quantity * 60)} audio seconds`
          : entry.metric === 'characters_1000' ? `${Math.round(entry.quantity * 1000).toLocaleString()} characters`
            : `${Math.round(entry.quantity).toLocaleString()} tokens`}</small>
      </div>)}</div>
    </> : <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
      No stage usage was captured for this call.
    </Typography>}
    {call.recording.status === 'ready' && <div className="call-recording-player-wrap">
      <Typography variant="body2" fontWeight={600}>
        Recording playback
      </Typography>
      <AudioWavePlayer src={path + '/recording'} />
    </div>}
    <Divider sx={{ my: 3 }} />
    <div className="call-transcript-heading">
      <Typography fontWeight={700}>Transcript</Typography>
      {transcriptEntries.length > transcriptPreviewLimit && <Button size="small" onClick={() => setShowAllTranscript(value => !value)}>
        {showAllTranscript ? 'Show less' : `Show more · ${transcriptEntries.length - transcriptPreviewLimit}`}
      </Button>}
    </div>
    {transcript.isPending ? <LoadingState label="Loading transcript…" variant="inline" /> : transcript.isError ? <Typography color="text.secondary">Transcript unavailable.</Typography>
      : transcriptEntries.length ? visibleTranscriptEntries.map((e: { event_id?: string; speaker: string; text: string }, i: number) =>
        <div className="transcript-line" key={e.event_id || i}><strong>{e.speaker}</strong><span>{e.text}</span></div>)
        : <Typography variant="body2" color="text.secondary">No final transcript entries.</Typography>}
    <Divider sx={{ my: 3 }} /><Typography fontWeight={700}>Post-call analysis</Typography>
    {analysis.isPending ? <LoadingState label="Loading analysis…" variant="inline" /> : analysis.isError
      ? <Typography variant="body2" color="text.secondary">Analysis status unavailable.</Typography>
      : <Stack spacing={1.5} sx={{ mt: 1.5 }}>
        <div className="detail-grid">
          <div><small>Analysis status</small><strong><Status value={analysis.data?.status || 'unavailable'} /></strong></div>
          <div><small>Webhook status</small><strong><Status value={analysis.data?.webhook?.status || 'unavailable'} /></strong></div>
          {analysis.data?.webhook?.attempts != null && <div><small>Webhook attempts</small><strong>{analysis.data.webhook.attempts}</strong></div>}
          {analysis.data?.webhook?.delivered_at && <div><small>Webhook delivered</small><strong>{analysis.data.webhook.delivered_at}</strong></div>}
        </div>
        {analysis.data?.error_code && <Alert severity="warning">Analysis error: {analysis.data.error_code}</Alert>}
        {analysis.data?.result != null
          ? <pre className="json-view">{JSON.stringify(analysis.data.result, null, 2)}</pre>
          : <Typography variant="body2" color="text.secondary">The structured result will appear here when evaluation completes.</Typography>}
      </Stack>}
  </Paper>;
}

function Dashboard({ session, featureEnabled }: { session: AuthSession; featureEnabled: (id: string) => boolean }) {
  const notify = useToast();
  const location = useLocation();
  const routerNavigate = useNavigate();
  const { mode, toggleMode } = useColorMode();
  const { role, canWrite, canManageMembers } = usePermissions();
  const page = pageForPath(location.pathname) || 'Overview';
  const agentRouteParts = location.pathname.split('/').filter(Boolean);
  const agentCreateMode = page === 'Agents' && location.pathname === `${pagePaths.Agents}/new`;
  const agentEditMode = page === 'Agents' && agentRouteParts[0] === 'agents' && agentRouteParts[2] === 'edit';
  const selectedAgentId = page === 'Agents' && !agentCreateMode && agentRouteParts[1]
    ? decodeURIComponent(agentRouteParts[1]) : undefined;
  const agentPageMode = agentCreateMode ? 'create' : agentEditMode ? 'edit' : selectedAgentId ? 'detail' : 'list';
  const websocketCreateMode = page === 'WebSocket' && location.pathname === `${pagePaths.WebSocket}/new`;
  const [menuOpen, setMenuOpen] = useState(false);
  const [teamOpen, setTeamOpen] = useState(false);
  const [copilotOpen, setCopilotOpen] = useState(false);
  const [profileMenuAnchor, setProfileMenuAnchor] = useState<HTMLElement | null>(null);
  const [openedCallId, setOpenedCallId] = useState<string | null>(null);
  const pageRefreshCheckpoints = useRef(new Map<Page, number>());
  const [callDetailWidth, setCallDetailWidth] = useState(720);
  const callDetailResizing = useRef(false);
  const [callChannelFilter, setCallChannelFilter] = useState('all');
  const [callStatusFilter, setCallStatusFilter] = useState('all');
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() => {
    try { return localStorage.getItem('chiefvoice.sidebarCollapsed') === 'true'; }
    catch { return false; }
  });
  const [filter, setFilter] = useState('');
  const [workspaceDateRange, setWorkspaceDateRange] = useState<DateRange>(defaultDateRange);
  const applyWorkspaceDateRange = (range: DateRange) => {
    setWorkspaceDateRange(range);
    setHistoryOffset(0);
    setInboundOffset(0);
    setUsageOffset(0);
  };
  const [historyOffset, setHistoryOffset] = useState(0);
  const [inboundOffset, setInboundOffset] = useState(0);
  const [historyLimit, setHistoryLimit] = useState(DEFAULT_TABLE_PAGE_SIZE);
  const [inboundLimit, setInboundLimit] = useState(DEFAULT_TABLE_PAGE_SIZE);
  const [usageOffset, setUsageOffset] = useState(0);
  const [usageLimit, setUsageLimit] = useState(DEFAULT_TABLE_PAGE_SIZE);
  const [phoneNumberCreateRequest, setPhoneNumberCreateRequest] = useState(0);
  const [knowledgeCreateRequest, setKnowledgeCreateRequest] = useState(0);
  const [mcpCreateRequest, setMcpCreateRequest] = useState(0);
  const queryClient = useQueryClient();
  const signOut = useMutation({ mutationFn: logout, onSuccess: () => {
    void queryClient.clear();
    window.location.reload();
  }, onError: e => notify(errorMessage(e), 'error') });
  const calls = useQuery({ queryKey: ['calls-summary', workspaceDateRange.from, workspaceDateRange.to],
    queryFn: () => getCalls(100, 0, undefined, false, workspaceDateRange.from, workspaceDateRange.to),
    enabled: (page === 'Overview' && featureEnabled('overview')) ||
      (page === 'Inbound' && featureEnabled('inbound')) || (page === 'Outbound' && featureEnabled('outbound')),
    staleTime: PAGE_REFRESH_WINDOW_MS, refetchOnMount: false });
  const usageCalls = useQuery({ queryKey: ['usage-calls-page', usageLimit, usageOffset, workspaceDateRange.from, workspaceDateRange.to],
    queryFn: () => getCallsPage(usageLimit, usageOffset, undefined, true, workspaceDateRange.from, workspaceDateRange.to),
    staleTime: PAGE_REFRESH_WINDOW_MS, refetchOnMount: false, enabled: page === 'Usage' && featureEnabled('usage') });
  const historyCalls = useQuery({ queryKey: ['call-history-page', historyLimit, historyOffset, workspaceDateRange.from, workspaceDateRange.to],
    queryFn: () => getCallsPage(historyLimit, historyOffset, undefined, false, workspaceDateRange.from, workspaceDateRange.to), staleTime: PAGE_REFRESH_WINDOW_MS, refetchOnMount: false,
    enabled: page === 'Call history' });
  const inboundHistoryCalls = useQuery({ queryKey: ['inbound-call-history-page', inboundLimit, inboundOffset, workspaceDateRange.from, workspaceDateRange.to],
    queryFn: () => getCallsPage(inboundLimit, inboundOffset, 'inbound', false, workspaceDateRange.from, workspaceDateRange.to), staleTime: PAGE_REFRESH_WINDOW_MS,
    refetchOnMount: false, enabled: page === 'Inbound' && featureEnabled('inbound') });
  const routeCallId = location.pathname.startsWith(`${pagePaths['Call history']}/`)
    ? decodeURIComponent(location.pathname.slice(pagePaths['Call history'].length + 1)) : null;
  const selectedCallId = openedCallId || routeCallId;
  const selectedCallQuery = useQuery({ queryKey: ['call-detail', selectedCallId],
    queryFn: () => getCall(selectedCallId!), enabled: Boolean(selectedCallId), staleTime: PAGE_REFRESH_WINDOW_MS,
    refetchOnMount: false });
  const capacity = useQuery({ queryKey: ['capacity'], queryFn: getCapacity,
    enabled: ['overview', 'phone_numbers', 'agents', 'websocket', 'inbound', 'outbound'].some(featureEnabled),
    staleTime: PAGE_REFRESH_WINDOW_MS, refetchOnMount: false });
  const workspaceCredits = useQuery({ queryKey: ['workspace-credits'], queryFn: getWorkspaceCredits,
    enabled: page === 'Overview' && featureEnabled('usage'), staleTime: PAGE_REFRESH_WINDOW_MS, refetchOnMount: false });
  const workspacePlan = useQuery({ queryKey: ['workspace-subscription-plan', customer],
    queryFn: getWorkspaceSubscriptionPlan, enabled: page === 'Overview' || page === 'Settings',
    staleTime: PAGE_REFRESH_WINDOW_MS, refetchOnMount: false });
  const recording = useQuery({ queryKey: ['recording'], queryFn: getRecording,
    enabled: ['phone_numbers', 'agents'].some(featureEnabled), staleTime: PAGE_REFRESH_WINDOW_MS, refetchOnMount: false });
  useEffect(() => {
    const now = Date.now();
    const lastCheckpoint = pageRefreshCheckpoints.current.get(page);
    if (lastCheckpoint === undefined) {
      pageRefreshCheckpoints.current.set(page, now);
      return;
    }
    if (now - lastCheckpoint < PAGE_REFRESH_WINDOW_MS) return;
    pageRefreshCheckpoints.current.set(page, now);
    for (const queryKey of PAGE_QUERY_KEY_PREFIXES[page] || []) {
      void queryClient.invalidateQueries({ queryKey, type: 'active' });
    }
  }, [page, queryClient]);
  useEffect(() => {
    try { localStorage.setItem('chiefvoice.sidebarCollapsed', String(sidebarCollapsed)); }
    catch { /* Sidebar state remains available for this session. */ }
  }, [sidebarCollapsed]);
  useEffect(() => {
    setFilter(''); setCallChannelFilter('all'); setCallStatusFilter('all');
  }, [page]);
  useEffect(() => {
    const onPointerMove = (event: PointerEvent) => {
      if (!callDetailResizing.current) return;
      const width = Math.max(420, Math.min(window.innerWidth - 16, window.innerWidth - event.clientX));
      setCallDetailWidth(width);
    };
    const onPointerUp = () => { callDetailResizing.current = false; };
    window.addEventListener('pointermove', onPointerMove);
    window.addEventListener('pointerup', onPointerUp);
    window.addEventListener('pointercancel', onPointerUp);
    return () => {
      window.removeEventListener('pointermove', onPointerMove);
      window.removeEventListener('pointerup', onPointerUp);
      window.removeEventListener('pointercancel', onPointerUp);
    };
  }, []);
  function navigate(p: Destination) {
    recordUiAction('app', p === 'Voice studio' ? 'navigate_voice_studio' : `navigate_${p.toLowerCase().replace(/[^a-z0-9]+/g, '_')}`);
    const nextPage: Page = p === 'Voice studio' ? 'Agents' : p;
    setOpenedCallId(null);
    routerNavigate(pagePaths[nextPage]);
    setFilter(''); setCallChannelFilter('all'); setCallStatusFilter('all'); setMenuOpen(false);
  }
  function select(c: Call) {
    setOpenedCallId(c.session_id);
    setMenuOpen(false);
  }
  function closeCallDetail() {
    setOpenedCallId(null);
    if (routeCallId) routerNavigate(pagePaths['Call history']);
  }
  const connected = capacity.isSuccess;
  function filterCallRows(rows: Call[]) {
    const needle = filter.trim().toLowerCase();
    return rows.filter(call => {
      const state = (call.state || '').toLowerCase();
      const outcome = (call.outcome || '').toLowerCase();
      const searchable = [call.session_id, call.channel, call.provider, call.direction, state, outcome]
        .filter(Boolean).join(' ').toLowerCase();
      const matchesSearch = searchable.includes(needle);
      const matchesChannel = callChannelFilter === 'all' || call.channel.toLowerCase() === callChannelFilter;
      const statusValues = [state, outcome];
      const matchesStatus = callStatusFilter === 'all' ||
        (callStatusFilter === 'active' && statusValues.some(value => ['active', 'answered', 'ringing', 'initiated'].includes(value))) ||
        (callStatusFilter === 'completed' && statusValues.includes('completed')) ||
        (callStatusFilter === 'failed' && statusValues.some(value =>
          ['failed', 'busy', 'voicemail', 'no_answer', 'no-answer', 'rejected', 'cancelled', 'canceled'].includes(value)));
      return matchesSearch && matchesChannel && matchesStatus;
    });
  }
  const incoming = (calls.data || []).filter(c => c.direction === 'inbound' && ['answered', 'active'].includes(c.state));
  const incomingCall = incoming[0];
  const visibleSidebarGroups = [
    ...groups,
    ...(session.is_super_admin ? [{ title: 'Platform administration', items: [
      { name: 'Platform pricing' as Page, icon: CircleDollarSign },
      { name: 'Feature flags' as Page, icon: SlidersHorizontal },
    ] }] : []),
  ].map(group => ({ ...group, items: group.items.filter(item => !featureForPage[item.name] || featureEnabled(featureForPage[item.name]!)) }))
    .filter(group => group.items.length > 0);
  const sidebarContent = (interactiveLogo: boolean) => <>
    <div className="sidebar-brand-row">
      <SidebarLogo collapsed={sidebarCollapsed} interactive={interactiveLogo}
        onToggle={() => setSidebarCollapsed(value => !value)} />
      <div className="sidebar-brand-copy">
        <strong>ChiefVoice</strong>
        <WorkspaceSwitcher sidebar />
      </div>
    </div>
    <IconButton className="drawer-close" aria-label="Close navigation" onClick={() => setMenuOpen(false)}><X size={20} /></IconButton>
    <nav aria-label="Main navigation">{visibleSidebarGroups.map(group => <div className="nav-group" key={group.title}><div className="nav-title">{group.title}</div>
      {group.items.map(({ name, icon: Icon }) => <button className={'nav-item ' + (page === name ? 'active' : '')} key={name} title={name} aria-label={name} aria-current={page === name ? 'page' : undefined} onClick={() => navigate(name)}>
        <Icon size={19} strokeWidth={name === 'MCP servers' ? 16 : 1.8} /><span>{name}</span></button>)}</div>)}
      <a className="nav-item sidebar-documentation-link" href="/documentation" target="_blank" rel="noopener noreferrer"
        title="Documentation" aria-label="Open documentation in a new tab">
        <BookOpen size={19} strokeWidth={1.8} /><span>Documentation</span><ExternalLink className="sidebar-docs-external" size={14} />
      </a>
    </nav>
    <div className="sidebar-footer">
      <button type="button" className="sidebar-profile" aria-label="Open profile menu"
        aria-haspopup="menu" aria-expanded={!!profileMenuAnchor}
        onClick={event => setProfileMenuAnchor(event.currentTarget)}>
        <span className="sidebar-profile-avatar"><UserRound size={18} /></span>
        <span className="sidebar-profile-copy"><strong>{session.user.display_name}</strong><small>{role} · {session.user.email}</small></span>
        <ChevronRight className="sidebar-profile-chevron" size={15} />
      </button>
    </div>
  </>;
  const refreshData = () => {
    pageRefreshCheckpoints.current.set(page, Date.now());
    recordUiAction('app', 'refresh');
    for (const queryKey of PAGE_QUERY_KEY_PREFIXES[page] || []) {
      void queryClient.invalidateQueries({ queryKey, type: 'active' });
    }
  };
  return <div className={'app-shell ' + (sidebarCollapsed ? 'sidebar-collapsed' : '')}>
  <aside className={'sidebar desktop-sidebar ' + (sidebarCollapsed ? 'collapsed' : '')}>{sidebarContent(true)}</aside>
  <Drawer open={menuOpen} onClose={() => setMenuOpen(false)} slotProps={{ paper: { className: 'mobile-drawer-paper' } }}>
    <aside className="sidebar drawer-sidebar">{sidebarContent(false)}</aside>
  </Drawer>
  <MuiMenu anchorEl={profileMenuAnchor} open={!!profileMenuAnchor} onClose={() => setProfileMenuAnchor(null)}
    className="profile-menu" slotProps={{ paper: { className: 'profile-menu-paper' } }}>
    <div className="profile-menu-header">
      <span className="profile-menu-avatar"><UserRound size={19} /></span>
      <span className="profile-menu-identity"><strong>{session.user.display_name}</strong><small>{session.user.email}</small>
        <em>{role}</em></span>
    </div>
    <Divider />
    {canManageMembers && <MenuItem onClick={() => { setProfileMenuAnchor(null); setTeamOpen(true); }}>
      <UsersRound size={17} /><span>Manage team</span><ChevronRight size={15} className="profile-menu-trailing" />
    </MenuItem>}
    <MenuItem onClick={() => { setProfileMenuAnchor(null); toggleMode(); }}>
      {mode === 'dark' ? <Sun size={17} /> : <Moon size={17} />}<span>Switch to {mode === 'dark' ? 'light' : 'dark'} theme</span>
    </MenuItem>
    <Divider />
    <MenuItem className="profile-menu-logout" disabled={signOut.isPending}
      onClick={() => { setProfileMenuAnchor(null); signOut.mutate(); }}>
      <LogOut size={17} /><span>{signOut.isPending ? 'Logging out…' : 'Log out'}</span>
    </MenuItem>
  </MuiMenu>
  <main className="main"><header className="topbar"><div className="crumb"><span>Workspace</span><ChevronRight size={15} /><strong>{page}</strong>
    <IconButton className="crumb-refresh" aria-label={`Refresh ${page}`} title={`Refresh ${page}`}
      onClick={refreshData}><RefreshCw size={16} /></IconButton></div>
    <div className="mobile-workspace-switcher"><WorkspaceSwitcher compact /></div>
    <div className="top-meta">
      {['Overview', 'Call history', 'Inbound', 'Usage'].includes(page) &&
        <DateRangeFilter value={workspaceDateRange} onApply={applyWorkspaceDateRange} />}
      {page === 'Agents' && agentPageMode === 'detail' && <div id="agent-detail-header-actions" className="agent-detail-header-actions" />}
      {featureEnabled('copilot') && <Tooltip title="Copilot" arrow><IconButton className="copilot-launcher"
        aria-label="Open Copilot" onClick={() => setCopilotOpen(true)}><Sparkles size={18} /></IconButton></Tooltip>}
      {canWrite && page === 'Agents' && agentPageMode === 'list' && <Button className="agent-header-create" variant="contained" size="small" aria-label="Create agent"
        startIcon={<Plus size={16} />} onClick={() => routerNavigate(`${pagePaths.Agents}/new`)}>
        <span>Create agent</span>
      </Button>}
      {canWrite && page === 'WebSocket' && !websocketCreateMode && <Button className="websocket-header-create" variant="contained" size="small" aria-label="Add WebSocket connection"
        startIcon={<Plus size={16} />} onClick={() => routerNavigate(`${pagePaths.WebSocket}/new`)}>
        <span>Add connection</span>
      </Button>}
      {canWrite && page === 'WebSocket' && websocketCreateMode && <div id="websocket-create-header-actions" className="websocket-create-header-actions" />}
      {canWrite && page === 'Phone numbers' && <Button className="phone-number-header-add" variant="contained" size="small" aria-label="Add connection"
        startIcon={<Plus size={16} />} onClick={() => setPhoneNumberCreateRequest(request => request + 1)}>
        <span>Add connection</span>
      </Button>}
      {canWrite && page === 'Knowledge base' && <Button className="knowledge-header-add" variant="contained" size="small" aria-label="Create knowledge base"
        startIcon={<Plus size={16} />} onClick={() => setKnowledgeCreateRequest(request => request + 1)}>
        <span>Create knowledge base</span>
      </Button>}
      {canWrite && page === 'MCP servers' && <Button className="mcp-header-add" variant="contained" size="small" aria-label="Add MCP server"
        startIcon={<Plus size={16} />} onClick={() => setMcpCreateRequest(request => request + 1)}>
        <span>Add MCP server</span>
      </Button>}
      <IconButton className="mobile-menu-button" aria-label="Open navigation" aria-expanded={menuOpen} onClick={() => setMenuOpen(true)}><Menu size={22} /></IconButton></div></header>
    <div className="content">
      {capacity.isError && <Alert severity="warning" sx={{ mb: 2 }}>Backend unavailable. {errorMessage(capacity.error)}</Alert>}
      {incomingCall && <div className="incoming-banner" role="status">
        <div className="incoming-icon"><PhoneIncoming size={20} /></div>
        <div className="incoming-copy"><strong>{incomingCall.state === 'active' ? 'Inbound call in progress' : 'Incoming call'}</strong>
          <span>{incomingCall.provider || 'Telephony'} · Session {incomingCall.session_id.slice(0, 8)}
            {incoming.length > 1 ? ' · ' + incoming.length + ' inbound sessions' : ''}</span></div>
        <Button variant="outlined" size="small" onClick={() => select(incomingCall)}>View session</Button>
      </div>}
      {page === 'Overview' && <Overview calls={calls.data || []} routes={capacity.data?.routes || []} connected={connected}
        dateRange={workspaceDateRange}
        recording={recording.data?.mode} runtimeEnabled={capacity.data?.live_runtime?.enabled ?? true}
        credits={workspaceCredits.data} showBilling={featureEnabled('usage')}
        plan={workspacePlan.data} planLoading={workspacePlan.isPending}
        billingLoading={workspaceCredits.isPending && featureEnabled('usage')}
        navigate={navigate} select={select} loading={calls.isPending || capacity.isPending || recording.isPending} />}
      {page === 'Call history' && (
        <div className="call-list-layout"><Paper className="panel call-list-panel table-panel" elevation={0}>
          <CallListToolbar eyebrow="Session log" title="Call history" search={filter} onSearch={setFilter}
            channel={callChannelFilter} onChannelChange={setCallChannelFilter} status={callStatusFilter}
            onStatusChange={setCallStatusFilter} onRefresh={() => { void historyCalls.refetch(); }}
            onClearFilters={() => { setFilter(''); setCallChannelFilter('all'); setCallStatusFilter('all'); }} />
          {historyCalls.isError ? <Alert severity="error">{errorMessage(historyCalls.error)}</Alert>
            : <>
              <CallTable calls={filterCallRows(historyCalls.data?.items || [])} loading={historyCalls.isPending}
                  onSelect={select} scrollClassName="call-list-scroll"
                  pagination={historyCalls.data?.pagination} offset={historyOffset} limit={historyLimit}
                  onPageChange={setHistoryOffset} onLimitChange={limit => { setHistoryLimit(limit); setHistoryOffset(0); }}
                  emptyTitle={filter || callChannelFilter !== 'all' || callStatusFilter !== 'all' ? 'No matching calls' : 'No calls yet'}
                  emptyText={filter || callChannelFilter !== 'all' || callStatusFilter !== 'all'
                    ? 'Try another search or filter.' : 'Completed and active sessions will appear here.'} />
            </>}
        </Paper></div>)}
      {page === 'Usage' && (usageCalls.isError ? <Alert severity="error">{errorMessage(usageCalls.error)}</Alert>
        : <UsagePage calls={usageCalls.data?.items || []} pagination={usageCalls.data?.pagination}
          offset={usageOffset} limit={usageLimit} onPageChange={setUsageOffset}
          onLimitChange={value => { setUsageLimit(value); setUsageOffset(0); }}
          onSelect={select} loading={usageCalls.isPending} />)}
      {page === 'Inbound' && <div className="call-list-layout"><Paper className="panel call-list-panel table-panel" elevation={0}>
        <CallListToolbar eyebrow="Inbound activity" title="Recent inbound calls" search={filter} onSearch={setFilter}
          channel={callChannelFilter} onChannelChange={setCallChannelFilter} status={callStatusFilter}
          onStatusChange={setCallStatusFilter} onRefresh={() => { void inboundHistoryCalls.refetch(); }}
          onClearFilters={() => { setFilter(''); setCallChannelFilter('all'); setCallStatusFilter('all'); }} />
        {inboundHistoryCalls.isError ? <Alert severity="error">{errorMessage(inboundHistoryCalls.error)}</Alert>
          : <>
            <CallTable calls={filterCallRows(inboundHistoryCalls.data?.items || [])} loading={inboundHistoryCalls.isPending}
                onSelect={select} scrollClassName="call-list-scroll"
                pagination={inboundHistoryCalls.data?.pagination} offset={inboundOffset} limit={inboundLimit}
                onPageChange={setInboundOffset} onLimitChange={limit => { setInboundLimit(limit); setInboundOffset(0); }}
                emptyTitle={filter || callChannelFilter !== 'all' || callStatusFilter !== 'all' ? 'No matching inbound calls' : 'No inbound calls yet'}
                emptyText={filter || callChannelFilter !== 'all' || callStatusFilter !== 'all'
                  ? 'Try another search or filter.' : 'Completed inbound calls will appear here.'} />
          </>}
      </Paper></div>}
      {page === 'Outbound' && (capacity.isPending ? <LoadingState label="Loading call routes…" variant="page" />
        : <OutboundPage routes={capacity.data?.routes || []} readOnly={!canWrite} />)}
      {page === 'WebSocket' && <WebSocketPage pageMode={websocketCreateMode ? 'create' : 'list'} />}
      {page === 'Agents' && <AgentsPage agentId={selectedAgentId} pageMode={agentPageMode} />}
      {page === 'Workflows' && <Paper className="panel workflow-placeholder" elevation={0}>
        <Empty title="No workflows configured" text="Workflow creation and execution are not connected yet." />
      </Paper>}
      {page === 'Phone numbers' && <PhoneNumbersPage routes={capacity.data?.routes || []} createRequest={canWrite ? phoneNumberCreateRequest : 0}
        onCreateHandled={() => setPhoneNumberCreateRequest(0)} />}
      {page === 'Knowledge base' && <KnowledgeBasePage createRequest={canWrite ? knowledgeCreateRequest : 0}
        onCreateHandled={() => setKnowledgeCreateRequest(0)} />}
      {page === 'MCP servers' && <MCPServersPage createRequest={canWrite ? mcpCreateRequest : 0}
        onCreateHandled={() => setMcpCreateRequest(0)} />}
      {page === 'Settings' && <SettingsPage key={customer} workspaceId={customer} canManage={canManageMembers} />}
      {page === 'Platform pricing' && session.is_super_admin && <PlatformPricingPage />}
      {page === 'Feature flags' && session.is_super_admin && <FeatureFlagsPage />}
    </div></main>
    <MobileBottomNav active={page} onSelect={name => navigate(name as Page)} moreGroups={visibleSidebarGroups} showDocumentation
      onProfile={anchor => setProfileMenuAnchor(anchor)}
      items={[{ name: 'Overview', icon: LayoutDashboard }, { name: 'Call history', label: 'Calls', icon: List },
        { name: 'Agents', icon: AudioLines }, { name: 'Usage', icon: Activity }]} />
    <Drawer anchor="right" open={Boolean(selectedCallId)} onClose={closeCallDetail}
      slotProps={{ paper: { className: 'call-detail-drawer-paper', style: { width: Math.min(callDetailWidth, window.innerWidth) } } }}>
      <div className="call-detail-drawer-shell">
        <div className="call-detail-resize-handle" role="separator" aria-label="Resize call details panel"
          aria-orientation="vertical" aria-valuemin={420} aria-valuemax={Math.max(420, window.innerWidth - 16)}
          aria-valuenow={Math.round(callDetailWidth)} tabIndex={0}
          onPointerDown={event => { event.preventDefault(); callDetailResizing.current = true; }}
          onKeyDown={event => {
            if (event.key === 'ArrowLeft') setCallDetailWidth(width => Math.max(420, width - 40));
            if (event.key === 'ArrowRight') setCallDetailWidth(width => Math.min(window.innerWidth - 16, width + 40));
          }} />
        <div className="call-detail-drawer-content">
          {selectedCallQuery.isPending ? <LoadingState label="Loading call…" variant="page" />
            : selectedCallQuery.isError || !selectedCallQuery.data
              ? <Alert severity="warning" action={<Button onClick={closeCallDetail}>Close</Button>}>This call is unavailable.</Alert>
              : <CallDetail key={selectedCallQuery.data.session_id} call={selectedCallQuery.data} close={closeCallDetail} />}
        </div>
      </div>
    </Drawer>
    <CopilotDrawer open={featureEnabled('copilot') && copilotOpen} page={page} onClose={() => setCopilotOpen(false)} onNavigate={navigate} />
    <WorkspaceTeamDialog open={teamOpen} onClose={() => setTeamOpen(false)} workspaceId={customer} />
  </div>;
}

type PlatformAdminPage = 'Analytics' | 'Pricing' | 'Credits' | 'Call capacity' | 'Feature flags' | PlatformCatalogCategory;
const platformAdminPaths: Record<PlatformAdminPage, string> = {
  Analytics: '/platform/', Pricing: '/platform/pricing', Credits: '/platform/credits',
  'Call capacity': '/platform/call-capacity', 'Feature flags': '/platform/features',
  Agents: '/platform/agents', LLM: '/platform/llm', STT: '/platform/stt', TTS: '/platform/tts', Telephony: '/platform/telephony',
};
const platformAdminPageForPath = (path: string): PlatformAdminPage =>
  (Object.entries(platformAdminPaths) as [PlatformAdminPage, string][]).find(([, route]) => route === path)?.[0] || 'Analytics';

function PlatformAdminConsole({ session }: { session: AuthSession }) {
  const location = useLocation();
  const routerNavigate = useNavigate();
  const queryClient = useQueryClient();
  const { mode, toggleMode } = useColorMode();
  const page = platformAdminPageForPath(location.pathname);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() => {
    try { return localStorage.getItem('chiefvoice.sidebarCollapsed') === 'true'; }
    catch { return false; }
  });
  const [menuOpen, setMenuOpen] = useState(false);
  const [profileMenuAnchor, setProfileMenuAnchor] = useState<HTMLElement | null>(null);
  const signOut = useMutation({ mutationFn: logout, onSuccess: () => {
    void queryClient.clear();
    window.location.reload();
  } });
  useEffect(() => {
    try { localStorage.setItem('chiefvoice.sidebarCollapsed', String(sidebarCollapsed)); }
    catch { /* Sidebar state remains available for this session. */ }
  }, [sidebarCollapsed]);

  const groups: { title: string; items: { name: PlatformAdminPage; icon: typeof Activity }[] }[] = [
    { title: 'Platform administration', items: [
      { name: 'Analytics', icon: Activity }, { name: 'Pricing', icon: CircleDollarSign }, { name: 'Credits', icon: CircleDollarSign },
      { name: 'Call capacity', icon: Gauge },
      { name: 'Feature flags', icon: SlidersHorizontal },
    ] },
    { title: 'Platform catalog', items: [
      { name: 'Agents', icon: AudioLines }, { name: 'LLM', icon: Sparkles }, { name: 'STT', icon: Mic },
      { name: 'TTS', icon: AudioLines }, { name: 'Telephony', icon: Phone },
    ] },
  ];
  const navigate = (next: PlatformAdminPage) => {
    routerNavigate(platformAdminPaths[next]);
    setMenuOpen(false);
  };
  const refreshData = () => { recordUiAction('platform_admin', 'refresh'); void queryClient.invalidateQueries(); };
  const sidebarContent = (interactiveLogo: boolean) => <>
    <div className="sidebar-brand-row">
      <SidebarLogo collapsed={sidebarCollapsed} interactive={interactiveLogo}
        onToggle={() => setSidebarCollapsed(value => !value)} />
      <div className="sidebar-brand-copy"><strong>ChiefVoice</strong><small className="platform-admin-brand-caption">Platform admin</small></div>
    </div>
    <IconButton className="drawer-close" aria-label="Close navigation" onClick={() => setMenuOpen(false)}><X size={20} /></IconButton>
    <nav aria-label="Platform administration navigation">{groups.map(group => <div className="nav-group" key={group.title}>
      <div className="nav-title">{group.title}</div>
      {group.items.map(({ name, icon: Icon }) => <button className={'nav-item ' + (page === name ? 'active' : '')} key={name}
        title={name} aria-label={name} aria-current={page === name ? 'page' : undefined} onClick={() => navigate(name)}>
        <Icon size={19} strokeWidth={1.8} /><span>{name}</span></button>)}
    </div>)}</nav>
    <div className="sidebar-footer"><button type="button" className="sidebar-profile" aria-label="Open profile menu"
      aria-haspopup="menu" aria-expanded={!!profileMenuAnchor} onClick={event => setProfileMenuAnchor(event.currentTarget)}>
      <span className="sidebar-profile-avatar"><UserRound size={18} /></span>
      <span className="sidebar-profile-copy"><strong>{session.user.display_name}</strong><small>Platform admin · {session.user.email}</small></span>
      <ChevronRight className="sidebar-profile-chevron" size={15} />
    </button></div>
  </>;
  return <div className={'app-shell platform-admin-shell ' + (sidebarCollapsed ? 'sidebar-collapsed' : '')}>
    <aside className={'sidebar desktop-sidebar ' + (sidebarCollapsed ? 'collapsed' : '')}>{sidebarContent(true)}</aside>
    <Drawer open={menuOpen} onClose={() => setMenuOpen(false)} slotProps={{ paper: { className: 'mobile-drawer-paper' } }}>
      <aside className="sidebar drawer-sidebar">{sidebarContent(false)}</aside>
    </Drawer>
    <MuiMenu anchorEl={profileMenuAnchor} open={!!profileMenuAnchor} onClose={() => setProfileMenuAnchor(null)}
      className="profile-menu" slotProps={{ paper: { className: 'profile-menu-paper' } }}>
      <div className="profile-menu-header">
        <span className="profile-menu-avatar"><UserRound size={19} /></span>
        <span className="profile-menu-identity"><strong>{session.user.display_name}</strong><small>{session.user.email}</small>
          <em>Platform admin</em></span>
      </div><Divider />
      <MenuItem onClick={() => { setProfileMenuAnchor(null); toggleMode(); }}>
        {mode === 'dark' ? <Sun size={17} /> : <Moon size={17} />}<span>Switch to {mode === 'dark' ? 'light' : 'dark'} theme</span>
      </MenuItem>
      <Divider />
      <MenuItem className="profile-menu-logout" disabled={signOut.isPending}
        onClick={() => { setProfileMenuAnchor(null); signOut.mutate(); }}>
        <LogOut size={17} /><span>{signOut.isPending ? 'Logging out…' : 'Log out'}</span>
      </MenuItem>
    </MuiMenu>
    <main className="main"><header className="topbar">
      <div className="crumb"><span>Platform</span><ChevronRight size={15} /><strong>{page}</strong>
        {page === 'Pricing' && <div id="platform-pricing-header-breadcrumbs" />}
        {page !== 'Pricing' && <IconButton className="crumb-refresh" aria-label={`Refresh ${page}`} title={`Refresh ${page}`}
          onClick={refreshData}><RefreshCw size={16} /></IconButton>}</div>
      <div className="top-meta"><div id="platform-admin-header-actions" />
        {page === 'Analytics' && <div id="platform-admin-analytics-filter" />}
        <IconButton className="mobile-menu-button" aria-label="Open navigation" aria-expanded={menuOpen}
        onClick={() => setMenuOpen(true)}><Menu size={22} /></IconButton></div>
    </header>
    <div className="content platform-admin-content">
      <Routes>
        <RouterRoute path="/platform/analytics" element={<Navigate to={platformAdminPaths.Analytics} replace />} />
        <RouterRoute path="/platform/" element={location.pathname === '/platform/'
          ? <PlatformAnalyticsPage /> : <Navigate to={platformAdminPaths.Analytics} replace />} />
        <RouterRoute path="/platform/pricing" element={<PlatformPricingPage />} />
        <RouterRoute path="/platform/credits" element={<PlatformCreditsPage />} />
        <RouterRoute path="/platform/call-capacity" element={<PlatformCallCapacityPage />} />
        <RouterRoute path="/platform/features" element={<FeatureFlagsPage />} />
        <RouterRoute path="/platform/agents" element={<PlatformCatalogPage category="Agents" />} />
        <RouterRoute path="/platform/llm" element={<PlatformCatalogPage category="LLM" />} />
        <RouterRoute path="/platform/stt" element={<PlatformCatalogPage category="STT" />} />
        <RouterRoute path="/platform/tts" element={<PlatformCatalogPage category="TTS" />} />
        <RouterRoute path="/platform/telephony" element={<PlatformCatalogPage category="Telephony" />} />
        <RouterRoute path="*" element={<Navigate to={platformAdminPaths.Analytics} replace />} />
      </Routes>
    </div></main>
    <MobileBottomNav active={page} onSelect={name => navigate(name as PlatformAdminPage)} moreGroups={groups}
      onProfile={anchor => setProfileMenuAnchor(anchor)}
      items={[{ name: 'Analytics', icon: Activity }, { name: 'Credits', icon: CircleDollarSign },
        { name: 'Call capacity', label: 'Capacity', icon: Gauge }, { name: 'LLM', icon: Sparkles }]} />
  </div>;
}

export default function App() {
  const location = useLocation();
  const isDocumentationRoute = location.pathname === '/documentation' || location.pathname.startsWith('/documentation/');
  const auth = useQuery({ queryKey: ['auth-session'], queryFn: getAuthSession, retry: false, staleTime: 60_000,
    enabled: !isDocumentationRoute });
  const session = auth.data;
  const featureFlags = useQuery({ queryKey: ['feature-flags'], queryFn: getFeatureFlags, retry: false,
    enabled: Boolean(session), staleTime: 0 });
  const workspace = session?.workspaces.find(item => item.id === customer);
  useEffect(() => {
    if (session && !workspace && session.workspaces[0]) switchWorkspace(session.workspaces[0].id);
  }, [session, workspace]);
  if (isDocumentationRoute) return <DocumentationPage />;
  if (auth.isPending) return <LoadingState label="Loading your workspace…" variant="screen" />;
  if (!session) return <AuthPage />;
  if (session.is_super_admin) return <PlatformAdminConsole session={session} />;
  if (!session.workspaces.length) return <div className="auth-loading"><Alert severity="error">Your account has no workspaces. Ask a workspace owner for an invitation.</Alert></div>;
  if (!workspace) return <LoadingState label="Opening workspace…" variant="screen" />;
  const featureEnabled = (id: string) => featureFlags.data?.flags.find(flag => flag.id === id)?.enabled ?? true;
  const dashboardRoutes = (Object.entries(pagePaths) as [Page, string][])
    .filter(([page]) => {
      if ((page === 'Platform pricing' || page === 'Feature flags') && !session.is_super_admin) return false;
      const flag = featureForPage[page];
      return !flag || featureEnabled(flag);
    });
  const firstAvailableRoute = dashboardRoutes.find(([page]) => page !== 'Platform pricing' && page !== 'Feature flags')?.[1];
  const fallbackPath = firstAvailableRoute || (session.is_super_admin ? pagePaths['Feature flags'] : '/features-disabled');
  return <PermissionsProvider role={(workspace.role || 'viewer') as WorkspaceRole}><Routes>
    <RouterRoute path="/overview" element={<Navigate to={featureEnabled('overview') ? pagePaths.Overview : fallbackPath} replace />} />
    {dashboardRoutes.map(([page, path]) => <RouterRoute key={page} path={path} element={<Dashboard session={session} featureEnabled={featureEnabled} />} />)}
    {featureEnabled('call_history') && <RouterRoute path={`${pagePaths['Call history']}/:sessionId`} element={<Dashboard session={session} featureEnabled={featureEnabled} />} />}
    {featureEnabled('agents') && <RouterRoute path={`${pagePaths.Agents}/new`} element={<Dashboard session={session} featureEnabled={featureEnabled} />} />}
    {featureEnabled('agents') && <RouterRoute path={`${pagePaths.Agents}/:agentId/edit`} element={<Dashboard session={session} featureEnabled={featureEnabled} />} />}
    {featureEnabled('agents') && <RouterRoute path={`${pagePaths.Agents}/:agentId`} element={<Dashboard session={session} featureEnabled={featureEnabled} />} />}
    {featureEnabled('websocket') && <RouterRoute path={`${pagePaths.WebSocket}/new`} element={<Dashboard session={session} featureEnabled={featureEnabled} />} />}
    <RouterRoute path="/features-disabled" element={<div className="features-disabled"><Typography component="h1">Features unavailable</Typography>
      <Typography>All workspace features are currently disabled. Contact your platform administrator.</Typography></div>} />
    <RouterRoute path="*" element={<Navigate to={fallbackPath} replace />} />
  </Routes></PermissionsProvider>;
}
