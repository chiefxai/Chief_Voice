import { useEffect, useRef, useState } from 'react';
import { BookOpen, ChevronDown, ChevronRight, Code2, ExternalLink, Moon, Sun } from 'lucide-react';
import { useColorMode } from './ColorModeProvider';

const outboundExample = `curl -X POST "https://voice.elvoryx.in/customers/WORKSPACE_ID/outbound" \\
  -H "Authorization: Bearer YOUR_WORKSPACE_API_KEY" \\
  -H "Content-Type: application/json" \\
  -H "Idempotency-Key: YOUR_UNIQUE_REQUEST_ID" \\
  -d '{
    "number_id": "PHONE_NUMBER_ID",
    "agent_id": "AGENT_ID",
    "destinations": ["+919876543210"],
    "mode": "immediate"
  }'`;

const directExample = `curl -X POST "https://voice.elvoryx.in/customers/WORKSPACE_ID/direct-sessions" \\
  -H "Authorization: Bearer YOUR_WORKSPACE_API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{
    "channel": "web",
    "recording": "platform",
    "agent_id": "AGENT_ID"
  }'`;

const outboundJavascriptExample = `const response = await fetch(
  "https://voice.elvoryx.in/customers/WORKSPACE_ID/outbound",
  {
    method: "POST",
    headers: {
      Authorization: "Bearer " + process.env.CHIEFVOICE_API_KEY,
      "Content-Type": "application/json",
      "Idempotency-Key": crypto.randomUUID(),
    },
    body: JSON.stringify({
      number_id: "PHONE_NUMBER_ID",
      agent_id: "AGENT_ID",
      destinations: ["+919876543210"],
      mode: "immediate",
    }),
  },
);
const batch = await response.json();`;

const outboundPythonExample = `import json
import os
import urllib.request
import uuid

request = urllib.request.Request(
    "https://voice.elvoryx.in/customers/WORKSPACE_ID/outbound",
    data=json.dumps({
        "number_id": "PHONE_NUMBER_ID",
        "agent_id": "AGENT_ID",
        "destinations": ["+919876543210"],
        "mode": "immediate",
    }).encode(),
    headers={
        "Authorization": f"Bearer {os.environ['CHIEFVOICE_API_KEY']}",
        "Content-Type": "application/json",
        "Idempotency-Key": str(uuid.uuid4()),
    },
    method="POST",
)
with urllib.request.urlopen(request) as response:
    batch = json.load(response)`;

const programmaticOutboundExample = `curl -X POST "https://voice.elvoryx.in/programmatic/customers/WORKSPACE_ID/outbound" \\
  -H "Authorization: Bearer YOUR_WORKSPACE_API_KEY" \\
  -H "Content-Type: application/json" \\
  -H "Idempotency-Key: YOUR_UNIQUE_REQUEST_ID" \\
  -d '{
    "number_id": "PHONE_NUMBER_ID",
    "agent_id": "AGENT_ID",
    "destinations": ["+919876543210"]
  }'`;

type DocumentationGuide = {
  id: string;
  title: string;
  summary: string;
  steps: string[];
  note?: string;
};

const workspaceGuides: DocumentationGuide[] = [
  { id: 'workspace-overview', title: 'Overview', summary: 'Start here for a date-scoped summary of call activity, account-wide shared capacity, credit balance, and recent usage.', steps: [
    'Use the date range control in the top right. Choose a preset or set From and To dates, then apply the range.',
    'Read Session monitor for the number of active sessions and the recent call-duration chart. This section reflects the selected period.',
    'Use the summary tiles to see session count, current capacity in use, average duration, and the recording mode.',
    'Review Credit overview for available, allocated, and used balance. Open View usage for the detailed ledger.',
    'Scroll to Call analytics and Recent calls to compare call mix, outcomes, duration, and individual sessions.',
  ], note: 'The overview is a summary. Use Call history and Usage for record-level details.' },
  { id: 'call-history', title: 'Call history', summary: 'Search the session log across WebSocket, inbound, and outbound channels and open a session for its available details.', steps: [
    'Set the date range to narrow the time period.', 'Search by session ID, channel, or status; use Filter call history for additional filters.',
    'Select a row to open session details. Check channel, start time, duration, and outcome first.',
    'When present, inspect the transcript, recording, and post-call analysis from the detail view.',
  ], note: 'Recordings and post-call analysis depend on the call configuration and may not exist for every session.' },
  { id: 'inbound-calls', title: 'Inbound calls', summary: 'Review incoming phone calls and connect each workspace number to an agent that can handle inbound conversations.', steps: [
    'Open Inbound and set a date range to focus the call list.', 'Open a row to see the session details, result, transcript, or recording when available.',
    'For new inbound traffic, connect a provider under Phone numbers and add or import a number.',
    'Enable inbound use for the number and assign an agent with a compatible connection. Confirm the number is active before sharing it.',
  ], note: 'If calls do not reach an agent, check the number assignment, provider status, and the agent’s inbound connection settings.' },
  { id: 'outbound-calls', title: 'Outbound calls', summary: 'Start one call or a batch of calls from a configured phone number and agent.', steps: [
    'Choose a number enabled for outbound calling and an agent assigned to that number.',
    'Add a destination in international format. Add more destinations to create a batch.',
    'Choose immediate dispatch or queue mode. Immediate dispatch starts eligible jobs now; queue mode waits for capacity.',
    'Review the number, agent, destinations, and mode before starting the batch.',
    'Track batch progress and open individual sessions from Outbound or Call history.',
  ], note: 'Dispatch is subject to account call limits, shared platform/runtime capacity, available credits, and telephony-provider restrictions.' },
  { id: 'agents', title: 'Agents', summary: 'Build a voice agent, configure its call behavior and voice, then test it before assigning it to live traffic.', steps: [
    'On Agents, select Create agent. Enter a clear name and choose Web & mobile, Phone calls, or both as the connection type.',
    'On Voice, choose languages supported by the selected STT and TTS models. Pick a voice and style, then preview the voice if preview controls are available.',
    'On Behavior, configure the system instructions and conversation settings. Expand Advanced model settings only when you need to tune model-specific values.',
    'Review post-call options, knowledge sources, MCP integrations, and webhook settings that are relevant to this agent.',
    'Save the agent. From its card or details page, use the play/test control to open a browser test. Grant microphone access when prompted and speak to the agent.',
    'For phone testing, choose the phone-call test option and use a configured number. Confirm the test destination before starting.',
  ], note: 'Test calls use real configured services and may consume account credits or provider usage.' },
  { id: 'knowledge-bases', title: 'Knowledge base', summary: 'Organize files and links in collections, then connect a ready collection to an agent so it can use that material.', steps: [
    'Select Create knowledge base and enter a short name and optional description.', 'Open Manage sources on the new collection.',
    'Add supported files or URLs. Check the processing state and wait until the source is ready.',
    'Return to Agents and attach the collection in the agent’s knowledge settings.',
    'Run a browser test and ask a question covered by the source to check that retrieval works.',
  ], note: 'Keep source content current. A source still processing or marked failed may not be available to an agent.' },
  { id: 'mcp-servers', title: 'MCP servers', summary: 'Register reusable Model Context Protocol connections and make approved tools available to agent configurations.', steps: [
    'Select Add MCP server and enter a recognizable name.', 'Choose Streamable HTTP or SSE, then enter the server endpoint.',
    'Set allowed domains and IP ranges when the connection should be restricted.',
    'For authenticated servers, configure the secret in the protected backend environment and reference its environment variable in the app.',
    'Save the server, open its details to confirm the connection settings, then select it in the appropriate agent configuration.',
  ], note: 'Never paste a bearer token or other secret into documentation, a server name, a screenshot, or a normal text field.' },
  { id: 'phone-numbers', title: 'Phone numbers', summary: 'Connect telephony providers and manage the numbers, call directions, and agents used by the workspace.', steps: [
    'Connect the supported telephony provider and complete its account setup.', 'Import or add a number through the connected provider.',
    'Set the number’s inbound and outbound capabilities, then assign the agent used for each direction.',
    'Check the provider and number status before using the number for a live call.',
    'If a number should not receive or place calls, turn off the relevant direction or remove the assignment.',
  ], note: 'Provider availability, number inventory, and call charges are controlled partly by the telephony provider.' },
  { id: 'websocket-connections', title: 'WebSocket connections', summary: 'Create a reusable direct-audio connection for browser and mobile clients and restrict which origins and networks may use it.', steps: [
    'Select Add connection and provide a name that identifies the client or application.',
    'Add allowed domains one per entry. Press Enter after each hostname; wildcards can cover subdomains.',
    'Add allowed IPv4/IPv6 addresses or CIDR ranges one per entry. Press Enter after each value.',
    'Leave either list empty to allow any value for that rule. When both lists have entries, requests must match both the domain and IP rules.',
    'Create the connection, then choose it in an agent configured for Web & mobile.',
  ], note: 'Allowlist changes affect which clients can connect. Use narrow domain and IP rules when access should be restricted.' },
  { id: 'usage', title: 'Usage', summary: 'Inspect activity and charges for calls, AI model usage, telephony, and credits over a selected period.', steps: [
    'Choose a date range to scope the tables and summary values.', 'Review the credit summary before drilling into usage entries.',
    'Open AI usage to review STT, TTS, and LLM components. Provider units and cost show your provider expense; customer units and cost show the amount billed to the account.',
    'Review telephony usage separately because carrier pricing is distinct from AI service pricing.',
    'Use table search, filters, and pagination to find a specific call or usage entry. Open a linked session for call context.',
  ], note: 'AI customer charges use the customer pricing units configured by platform administration. Provider expense uses the provider’s actual metered units.' },
  { id: 'settings', title: 'Settings', summary: 'Review the account-wide call allowance, manage workspace API keys, and choose default recording and test behavior.', steps: [
    'Review Subscription plan. The concurrency and calls-per-minute allowance is shared across workspaces in the same account.',
    'In API keys, enter a descriptive name and choose Generate API key. Copy the secret from the one-time result and store it in your server’s secret manager.',
    'Check Call defaults to set platform recording and the default browser or phone-call test mode.',
    'Use Recording notice to enable or disable the announcement used for phone calls.',
    'Revoke an API key if it is no longer needed or may have been exposed.',
  ], note: 'The API key is shown once. Do not add a key value to browser code, screenshots, tickets, or source control.' },
];

const adminGuides: DocumentationGuide[] = [
  { id: 'admin-analytics', title: 'Analytics', summary: 'Review platform-wide call, service, and usage activity for a custom date range.', steps: [
    'Open the date filter in the header. Set From and To dates or choose a preset, then apply.',
    'Use summary cards to get platform totals for the selected period.',
    'Read charts to spot changes in call volume, outcomes, and service activity.',
    'Use tables and filters to investigate workspaces or records. Open a row for its details when available.',
  ], note: 'The date filter scopes supported dashboard tables as well as summary charts.' },
  { id: 'admin-pricing', title: 'Pricing', summary: 'Set actual provider expense and customer-facing rates independently for each model and service.', steps: [
    'Choose LLM, STT, or TTS, then choose a provider and model. Configure telephony rates separately under Telephony.',
    'For each input and output row, enter Provider usage unit and Provider cost using the provider’s actual metering unit.',
    'Choose a separate Customer usage unit. AI customer units can include tokens, characters, seconds, or active call minutes.',
    'Enter Customer usage cost. Set input and output charges separately; both may use overall active call time when time-based pricing is selected.',
    'Review the values and currency, then save. Customer call charges combine the configured AI and telephony components.',
  ], note: 'Provider costs are your expense. Customer rates determine the amount billed to the account; telephony charges remain separate from AI pricing.' },
  { id: 'admin-credits', title: 'Credits', summary: 'Inspect shared account balances and add a credit allocation with an audit reason.', steps: [
    'Choose a date range to review the relevant ledger period.', 'Find the account in the balances table and compare allocated, used, and available amounts.',
    'Select Allocate, enter the amount and a clear reason, and submit the allocation.',
    'Confirm the updated balance and review the corresponding ledger entry.',
  ], note: 'Credit balances are shared by the account owner across that account’s workspaces.' },
  { id: 'admin-call-capacity', title: 'Call capacity', summary: 'Configure shared account plans and platform-wide call admission safeguards.', steps: [
    'Create or edit a plan. Set concurrent calls and call starts allowed in the rolling minute.',
    'Set the default plan for new accounts. Assign a different plan to an account when needed.',
    'Check that platform and runtime safeguards are high enough for the capacity you intend to offer.',
    'Review account assignments and active use to see which plan is in effect.',
  ], note: 'A plan allowance is shared across all workspaces under an account. Global platform or runtime limits may still block a call first.' },
  { id: 'admin-provider-catalog', title: 'Provider catalog', summary: 'Manage which voice, LLM, STT, TTS, and telephony providers and models are available to the platform.', steps: [
    'Open a catalog category and select a provider card to inspect its setup.', 'Review available models, languages, voices, and capabilities before changing defaults.',
    'Configure credentials through protected controls. Keep secret values out of notes and ordinary text fields.',
    'Set the default model or provider when supported, save, and verify active/default labels.',
    'Check Pricing separately when changing provider expense or customer rates.',
  ] },
];

const apiSections = [
  ['api-overview', 'API overview'], ['api-authentication', 'Authentication'], ['api-outbound', 'Outbound phone calls'],
  ['api-programmatic-outbound', 'Queued outbound calls'], ['api-direct', 'Direct WebSocket sessions'],
  ['api-tracking', 'Track a call'], ['api-errors', 'Errors and limits'],
];
const documentationGroups = [
  { id: 'platform', title: 'Platform documentation', sections: [...workspaceGuides, ...adminGuides].map(({ id, title }) => [id, title]) },
  { id: 'api', title: 'API documentation', sections: apiSections },
];
const allDocumentationSections = documentationGroups.flatMap(group => group.sections);

function PlatformGuideSection({ guide, category = 'PLATFORM DOCUMENTATION' }: {
  guide: DocumentationGuide;
  category?: string;
}) {
  return <section id={guide.id} className="api-doc-section api-doc-platform-section">
    <div className="api-doc-section-type">{category}</div>
    <h2>{guide.title}</h2>
    <div className="api-doc-use-case"><small>USE CASE</small><p>{guide.summary}</p></div>
    <h3>Steps</h3>
    <ol className="api-doc-steps">{guide.steps.map(step => <li key={step}>{step}</li>)}</ol>
    {guide.note && <p className="api-doc-guide-note">{guide.note}</p>}
  </section>;
}

function CodeBlock({ children, language = 'text' }: { children: string; language?: string }) {
  return <div className="api-doc-code-window">
    <div className="api-doc-code-titlebar" aria-hidden="true"><span /><span /><span /><small>{language}</small></div>
    <pre className="api-doc-code"><code>{children}</code></pre>
  </div>;
}

function CodeExampleSwitcher({ examples }: { examples: { label: string; language: string; code: string }[] }) {
  const [active, setActive] = useState(examples[0].label);
  const selected = examples.find(example => example.label === active) || examples[0];
  return <div className="api-doc-example-switcher">
    <div className="api-doc-example-tabs" role="tablist" aria-label="Choose code example language">
      {examples.map(example => <button key={example.label} type="button" role="tab"
        aria-selected={selected.label === example.label} onClick={() => setActive(example.label)}>{example.label}</button>)}
    </div>
    <CodeBlock language={selected.language}>{selected.code}</CodeBlock>
  </div>;
}

export default function DocumentationPage() {
  const { mode, toggleMode } = useColorMode();
  const [activeSection, setActiveSection] = useState('workspace-overview');
  const [expandedGroups, setExpandedGroups] = useState<Set<string>>(() => new Set(['platform', 'api']));
  const activeNavLink = useRef<HTMLAnchorElement | null>(null);
  useEffect(() => {
    const observer = new IntersectionObserver(entries => {
      const visible = entries.filter(entry => entry.isIntersecting)
        .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
      if (visible[0]) setActiveSection(visible[0].target.id);
    }, { rootMargin: '-96px 0px -70% 0px', threshold: 0 });
    allDocumentationSections.forEach(([id]) => {
      const section = document.getElementById(id);
      if (section) observer.observe(section);
    });
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    if (window.matchMedia('(max-width: 760px)').matches) {
      activeNavLink.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest', inline: 'center' });
    }
  }, [activeSection]);
  return <div className="api-docs-shell">
    <header className="api-docs-topbar">
      <a className="api-docs-brand" href="/" aria-label="ChiefVoice workspace">
        <img src="/chiefvoice-logo.png" alt="" /><span><strong>ChiefVoice</strong><small>API documentation</small></span>
      </a>
      <div className="api-docs-top-actions">
        <button type="button" className="api-docs-theme-toggle" onClick={toggleMode}
          aria-label={`Switch to ${mode === 'dark' ? 'light' : 'dark'} theme`} title={`Switch to ${mode === 'dark' ? 'light' : 'dark'} theme`}>
          {mode === 'dark' ? <Sun size={16} /> : <Moon size={16} />}<span>{mode === 'dark' ? 'Light' : 'Dark'} theme</span>
        </button>
        <a className="api-docs-back-link" href="/">Open workspace <ExternalLink size={15} /></a>
      </div>
    </header>
    <div className="api-docs-layout">
      <aside className="api-docs-sidebar" aria-label="Documentation navigation">
        <div className="api-docs-sidebar-label"><BookOpen size={16} /> Documentation navigation</div>
        <div className="api-docs-nav-groups">{documentationGroups.map(group => {
          const expanded = expandedGroups.has(group.id);
          return <div className="api-doc-nav-group" key={group.title}>
            <button type="button" className="api-docs-nav-group-toggle" aria-expanded={expanded}
              aria-controls={`api-doc-nav-${group.id}`} onClick={() => setExpandedGroups(current => {
                const next = new Set(current);
                if (next.has(group.id)) next.delete(group.id); else next.add(group.id);
                return next;
              })}><span>{group.title}</span><ChevronDown size={15} className={expanded ? 'is-expanded' : ''} /></button>
            {expanded && <nav id={`api-doc-nav-${group.id}`}>{group.sections.map(([id, label]) => <a key={id} href={`#${id}`} className={activeSection === id ? 'is-active' : ''}
              ref={activeSection === id ? activeNavLink : undefined} aria-current={activeSection === id ? 'location' : undefined}
              onClick={() => setActiveSection(id)}>{label}</a>)}</nav>}
          </div>;
        })}</div>
      </aside>
      <main className="api-docs-content">
        <div className="api-docs-eyebrow"><Code2 size={15} /> DEVELOPER DOCUMENTATION</div>
        <h1>ChiefVoice platform and API guide</h1>
        <p className="api-docs-lead">Learn what each workspace and admin page is for, follow common setup steps, and use the API to integrate voice calls.</p>

        <div className="api-doc-platform-intro"><div className="api-doc-section-type">PLATFORM DOCUMENTATION</div>
          <h2>Workspace and platform pages</h2>
          <p>These guides explain the purpose of each page and the usual steps to complete common tasks. Data and available controls depend on your workspace and role.</p>
        </div>
        {workspaceGuides.map(guide => <PlatformGuideSection key={guide.id} guide={guide} />)}
        <section className="api-doc-platform-intro api-doc-admin-intro">
          <div className="api-doc-section-type">PLATFORM ADMINISTRATION</div>
          <h2>Admin pages</h2>
          <p>Platform administration pages are available only to authorized platform administrators.</p>
        </section>
        {adminGuides.map(guide => <PlatformGuideSection key={guide.id} guide={guide} category="PLATFORM ADMINISTRATION" />)}

        <section id="api-overview" className="api-doc-section api-doc-api-section">
          <div className="api-doc-section-type">API DOCUMENTATION</div>
          <h2>API overview</h2>
          <p>Call endpoints are scoped to a workspace. Use that workspace’s ID in the URL and a workspace API key in the Authorization header. Keep API keys on your server; do not put them in browser or mobile client code.</p>
          <div className="api-doc-callout"><strong>Base URL</strong><code>https://voice.elvoryx.in</code></div>
        </section>

        <section id="api-authentication" className="api-doc-section api-doc-api-section">
          <div className="api-doc-section-type">API DOCUMENTATION</div>
          <h2>Authentication</h2>
          <p>Create a key in your workspace’s <strong>Settings → API keys</strong>. The key is shown once when created. Send it as a bearer token on each API request.</p>
          <CodeBlock language="http">{'Authorization: Bearer YOUR_WORKSPACE_API_KEY'}</CodeBlock>
          <p className="api-doc-muted">A key only grants access to its workspace. Revoke it from Settings if it is exposed or no longer needed.</p>
        </section>

        <section id="api-outbound" className="api-doc-section api-doc-api-section">
          <div className="api-doc-section-type">API DOCUMENTATION</div>
          <div className="api-doc-section-heading"><div><span className="api-doc-method">POST</span><code>/customers/{'{workspace_id}'}/outbound</code></div><ChevronRight size={18} /></div>
          <h2>Start an outbound phone call</h2>
          <p>Pass one destination to place one call. The same endpoint accepts multiple destinations for a batch.</p>
          <CodeExampleSwitcher examples={[
            { label: 'cURL', language: 'bash', code: outboundExample },
            { label: 'JavaScript', language: 'javascript', code: outboundJavascriptExample },
            { label: 'Python', language: 'python', code: outboundPythonExample },
          ]} />
          <div className="api-doc-table-wrap"><table><thead><tr><th>Field</th><th>Required</th><th>Description</th></tr></thead><tbody>
            <tr><td><code>number_id</code></td><td>Yes</td><td>Workspace phone number used as the caller ID.</td></tr>
            <tr><td><code>agent_id</code></td><td>Yes</td><td>Agent configured for outbound calls from this phone number.</td></tr>
            <tr><td><code>destinations</code></td><td>Yes</td><td>Array of destination phone numbers in international format. One item starts one call.</td></tr>
            <tr><td><code>mode</code></td><td>Yes</td><td><code>immediate</code> starts dispatch now; <code>queue</code> waits for capacity.</td></tr>
            <tr><td><code>recording_mode</code></td><td>No</td><td><code>off</code>, <code>platform</code>, or <code>provider</code>, when supported.</td></tr>
          </tbody></table></div>
          <p>Send between 1 and 1,000 destinations per request. A successful request returns <code>202 Accepted</code> with a <code>batch_id</code> and job details. Include a unique <code>Idempotency-Key</code> header so a retry does not create duplicate calls.</p>
          <CodeBlock language="json">{`{
  "batch_id": "BATCH_ID",
  "status": "pending",
  "mode": "immediate",
  "jobs": [
    {
      "job_id": "JOB_ID",
      "destination": "+919876543210",
      "status": "pending"
    }
  ]
}`}</CodeBlock>
        </section>

        <section id="api-programmatic-outbound" className="api-doc-section api-doc-api-section">
          <div className="api-doc-section-type">EXPERIMENTAL PROGRAMMATIC ENDPOINT</div>
          <div className="api-doc-section-heading"><div><span className="api-doc-method">POST</span><code>/programmatic/customers/{'{workspace_id}'}/outbound</code></div><ChevronRight size={18} /></div>
          <h2>Queue an outbound phone call</h2>
          <p>This separate endpoint accepts a telephony call request and queues carrier dispatch in the background. It is intended for server-side API-key use and does not change the existing workspace outbound endpoint or direct WebSocket flow.</p>
          <CodeBlock language="bash">{programmaticOutboundExample}</CodeBlock>
          <div className="api-doc-table-wrap"><table><thead><tr><th>Field</th><th>Required</th><th>Description</th></tr></thead><tbody>
            <tr><td><code>number_id</code></td><td>Yes</td><td>Workspace phone number enabled for outbound calling.</td></tr>
            <tr><td><code>agent_id</code></td><td>Yes</td><td>Telephony agent configured to use the selected number.</td></tr>
            <tr><td><code>destinations</code></td><td>Yes</td><td>One or more destination phone numbers in international format.</td></tr>
            <tr><td><code>recording_mode</code></td><td>No</td><td><code>off</code>, <code>platform</code>, or <code>provider</code>, when supported.</td></tr>
          </tbody></table></div>
          <p>Always send a unique <code>Idempotency-Key</code>. The endpoint returns <code>202 Accepted</code> after the request is saved and queued. That means the request is accepted for processing; it does not mean the carrier has placed or connected the call yet.</p>
          <h3>Check dispatch status</h3>
          <CodeBlock language="http">{'GET /programmatic/customers/{workspace_id}/outbound/{batch_id}'}</CodeBlock>
          <p className="api-doc-muted">The pilot service uses zero minimum instances to avoid an always-on instance charge. Its first request after idle can still cold-start, and the queue may add dispatch delay. Reusing the same idempotency key is safe when retrying an uncertain request.</p>
        </section>

        <section id="api-direct" className="api-doc-section api-doc-api-section">
          <div className="api-doc-section-type">API DOCUMENTATION</div>
          <div className="api-doc-section-heading"><div><span className="api-doc-method">POST</span><code>/customers/{'{workspace_id}'}/direct-sessions</code></div><ChevronRight size={18} /></div>
          <h2>Create a direct WebSocket session</h2>
          <p>Use this flow for a browser or mobile client. Create the session from your server, then have the client connect to the returned short-lived WebSocket URL.</p>
          <CodeBlock language="bash">{directExample}</CodeBlock>
          <div className="api-doc-table-wrap"><table><thead><tr><th>Field</th><th>Required</th><th>Description</th></tr></thead><tbody>
            <tr><td><code>channel</code></td><td>Yes</td><td><code>web</code> or <code>mobile</code>.</td></tr>
            <tr><td><code>recording</code></td><td>No</td><td><code>platform</code> or <code>off</code>. Defaults to <code>platform</code>.</td></tr>
            <tr><td><code>agent_id</code></td><td>No</td><td>Agent to use for the session.</td></tr>
            <tr><td><code>websocket_connection_id</code></td><td>No</td><td>Workspace WebSocket connection to apply its access rules.</td></tr>
            <tr><td><code>test_mode</code></td><td>No</td><td>Allows an agent configured for telephony to be used for testing.</td></tr>
          </tbody></table></div>
          <p>The response includes <code>websocket_url</code>, <code>expires_in_seconds</code>, and audio format settings. The URL expires after 45 seconds. Connect promptly. The stream uses mono, 24 kHz, signed 16-bit PCM (<code>pcm_s16le</code>).</p>
          <h3>WebSocket audio protocol</h3>
          <ul className="api-doc-list">
            <li>Send caller audio as binary PCM frames. Do not include WAV headers or Base64 encode the audio.</li>
            <li>Use short frames (around 20 ms); each frame must be non-empty and no longer than 250 ms.</li>
            <li>The server sends assistant audio as binary PCM frames. It may also send JSON controls such as <code>{'{"type":"ready"}'}</code>, <code>checkpoint</code>, and <code>clear</code>.</li>
            <li>When the client finishes playing a checkpoint, reply with <code>checkpoint_reached</code> and the same checkpoint name. After stopping and discarding buffered playback on <code>clear</code>, reply with <code>audio_cleared</code>.</li>
          </ul>
        </section>

        <section id="api-tracking" className="api-doc-section api-doc-api-section">
          <div className="api-doc-section-type">API DOCUMENTATION</div>
          <h2>Track a call</h2>
          <p>Poll an outbound batch to read its status and job results:</p>
          <CodeBlock language="http">{'GET /customers/{workspace_id}/outbound/{batch_id}'}</CodeBlock>
          <p>For an individual session, use:</p>
          <CodeBlock language="http">{'GET /customers/{workspace_id}/calls/{session_id}'}</CodeBlock>
        </section>

        <section id="api-errors" className="api-doc-section api-doc-api-section">
          <div className="api-doc-section-type">API DOCUMENTATION</div>
          <h2>Errors and limits</h2>
          <div className="api-doc-table-wrap"><table><thead><tr><th>Status</th><th>Meaning</th></tr></thead><tbody>
            <tr><td><code>401</code></td><td>Missing, invalid, or revoked API key.</td></tr>
            <tr><td><code>403</code></td><td>The request is not allowed by workspace access rules.</td></tr>
            <tr><td><code>404</code></td><td>Workspace resource, phone number, agent, or call was not found.</td></tr>
            <tr><td><code>409</code></td><td>Capacity is unavailable, or an idempotency key was reused with a different request.</td></tr>
            <tr><td><code>422</code></td><td>Request fields are invalid or the agent and phone number are not configured for this call.</td></tr>
            <tr><td><code>429</code></td><td>A call-start rate limit was reached. Check the <code>Retry-After</code> header before retrying.</td></tr>
          </tbody></table></div>
          <p className="api-doc-muted">Calls are subject to workspace call limits, shared platform capacity, available credits, and telephony provider restrictions.</p>
        </section>
        <footer className="api-docs-footer">ChiefVoice API documentation · Use workspace API keys securely.</footer>
      </main>
    </div>
  </div>;
}
