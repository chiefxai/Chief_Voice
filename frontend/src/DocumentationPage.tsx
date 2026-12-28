import { useEffect, useRef, useState } from 'react';
import { BookOpen, ChevronRight, Code2, ExternalLink, Moon, Sun } from 'lucide-react';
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

type DocumentationGuide = {
  id: string;
  title: string;
  summary: string;
  steps: string[];
  note?: string;
};

const workspaceGuides: DocumentationGuide[] = [
  { id: 'workspace-overview', title: 'Overview', summary: 'A workspace-wide snapshot of call activity, shared capacity, plan status, and credit balance.', steps: [
    'Choose the date range you want to review.', 'Review active sessions, recent call duration, capacity, and billing summary.',
    'Open Call history or Usage to inspect the underlying records.',
  ] },
  { id: 'call-history', title: 'Call history', summary: 'Find a past or active call and inspect the session details available to your role.', steps: [
    'Choose a date range and use the table search or filters to narrow the results.', 'Select a session to open its details.',
    'Review status, direction, duration, transcript, recording, or post-call analysis when each is available.',
  ], note: 'A recording or analysis may not be available for every call.' },
  { id: 'inbound-calls', title: 'Inbound calls', summary: 'Review calls received through the workspace’s configured phone numbers.', steps: [
    'Open Inbound to review the inbound call list and its date range.', 'Select a call to inspect its session details.',
    'To receive new calls, connect a telephony provider, add a number, and assign an inbound-ready agent.',
  ] },
  { id: 'outbound-calls', title: 'Outbound calls', summary: 'Start one or more outbound calls through an assigned workspace phone number.', steps: [
    'Choose an outbound-capable number and an agent assigned to that number.',
    'Enter one destination for a single call, or multiple destinations for a batch.',
    'Choose immediate dispatch or queue mode, review the request, and start it.',
    'Follow the batch and individual call statuses in the resulting activity or Call history.',
  ], note: 'The request is subject to workspace call limits, shared service capacity, credits, and provider restrictions.' },
  { id: 'agents', title: 'Agents', summary: 'Create and configure the voice agent that handles live conversations and optional post-call work.', steps: [
    'Choose Create agent and enter a recognizable name and connection type.',
    'Select supported languages, speech models, voice, and style.',
    'Set the live conversation behavior and any post-call analysis, knowledge, MCP, or webhook options offered in the wizard.',
    'Save the agent, then use its details page to review configuration or run a test.',
  ] },
  { id: 'workflows', title: 'Workflows', summary: 'The Workflows navigation page is reserved for workflow configuration.', steps: [
    'Open Workflows to check the current page state.',
    'Workflow creation and execution are not connected yet, so workflows cannot currently be created or run from this page.',
  ], note: 'This section is visible in navigation but is not an active workflow builder.' },
  { id: 'knowledge-bases', title: 'Knowledge base', summary: 'Create a collection of source material that agents can use when responding.', steps: [
    'Create a knowledge base with a name and optional description.', 'Open Manage sources for that collection.',
    'Add supported files or URLs, then wait for processing to finish.', 'Attach the ready knowledge base to an agent’s post-call or knowledge configuration as needed.',
  ] },
  { id: 'mcp-servers', title: 'MCP servers', summary: 'Register reusable Model Context Protocol servers for agent post-call integrations.', steps: [
    'Choose Add MCP server and provide a unique name.', 'Select Streamable HTTP or SSE and enter the server endpoint.',
    'If authentication is needed, store the secret in the backend environment and enter only its environment variable name.',
    'Save the server and select it in the relevant agent configuration.',
  ], note: 'Do not put bearer-token values in the server name or environment-variable-name field.' },
  { id: 'phone-numbers', title: 'Phone numbers', summary: 'Connect telephony accounts, import provider numbers, and set their call direction and agent assignment.', steps: [
    'Connect a supported telephony provider account.', 'Fetch or add a number from that connected account.',
    'Configure whether the number handles inbound calls, outbound calls, or both.',
    'Assign compatible agents and review the number’s status before using it.',
  ] },
  { id: 'websocket-connections', title: 'WebSocket connections', summary: 'Create a direct audio connection for browser or mobile clients and optionally restrict where it can be used.', steps: [
    'Choose Add connection and give it a name.', 'Enter allowed domains and IP addresses as separate entries; leave a list empty to allow any value for that rule.',
    'Create the connection, then select it in an agent that uses a direct WebSocket connection.',
  ], note: 'When both allowlists contain rules, requests must satisfy both the domain and IP rules.' },
  { id: 'usage', title: 'Usage', summary: 'Review call records, provider usage, customer-facing charges, and available account credits.', steps: [
    'Choose a date range and select the provider connection when reviewing provider usage.',
    'Review call duration and recorded AI usage by STT, TTS, and LLM where reported.',
    'Use the rate controls available to your role to review or update telephony usage rates.',
    'Open credit details to review available, allocated, and used balance.',
  ], note: 'Provider costs use provider-reported units. Customer prices follow the customer usage units configured by the platform.' },
  { id: 'settings', title: 'Settings', summary: 'Review the shared account call plan, manage workspace API keys, and configure default call behavior.', steps: [
    'Review the plan and its shared concurrency and call-start limits across the account’s workspaces.',
    'Create a named API key for server-side integrations and copy it when it is shown; it cannot be displayed again.',
    'Set platform recording, default live-test mode, and recording notice behavior.',
    'Revoke API keys that should no longer be used.',
  ], note: 'Treat API keys as credentials and keep them out of browser code, source control, and screenshots.' },
];

const adminGuides: DocumentationGuide[] = [
  { id: 'admin-analytics', title: 'Analytics', summary: 'Review platform-wide call, usage, and service activity over a selected date range.', steps: [
    'Choose a date range in the analytics header.', 'Review summary metrics and charts for that period.',
    'Use the available tables or filters to narrow the platform-wide results.',
  ] },
  { id: 'admin-pricing', title: 'Pricing', summary: 'Configure provider cost and customer-facing rates for AI models and telephony.', steps: [
    'Choose a service category, then a provider, then a model for STT, TTS, or LLM.',
    'Set provider usage units and costs separately from customer usage units and charges.',
    'For customer AI rates, choose the unit that matches your pricing plan, including active call seconds or minutes where offered.',
    'Configure telephony rates separately, review the values, and save changes.',
  ], note: 'Provider-metered expense and customer-billed usage are separate values. Never enter provider credentials in pricing fields.' },
  { id: 'admin-credits', title: 'Credits', summary: 'Inspect shared owner balances and allocate account credits.', steps: [
    'Find the account owner in the balances table.', 'Review allocated, used, and available balance.',
    'Choose Allocate, enter an amount and reason, and confirm the grant.',
  ] },
  { id: 'admin-call-capacity', title: 'Call capacity', summary: 'Set account-level concurrency and call-start limits, plus platform-wide service safeguards.', steps: [
    'Create or edit a reusable plan with concurrent-call and call-start-per-minute limits.',
    'Set the default plan for new accounts or assign a plan to an account.',
    'Review the service safeguards and ensure they are at least as high as the capacity you intend to offer.',
  ], note: 'Account plans are shared across all workspaces belonging to that account. Platform/runtime safeguards can still be the tighter limit.' },
  { id: 'admin-feature-flags', title: 'Feature flags', summary: 'Control which product features are available across the platform.', steps: [
    'Review the feature list and current enabled state.', 'Toggle a feature to enable or disable it.',
    'Refresh affected pages and verify the navigation and API behavior for the intended rollout.',
  ] },
  { id: 'admin-provider-catalog', title: 'Provider catalog', summary: 'Manage provider integrations and model options for Agents, LLM, STT, TTS, and Telephony.', steps: [
    'Choose a catalog category and provider.', 'Review available models or capabilities and select the default where supported.',
    'Configure provider credentials through the credential controls; secret values remain in the protected credential flow.',
    'Save model, voice, language, or provider settings and check the active/default indicators.',
  ] },
];

const apiSections = [
  ['api-overview', 'API overview'], ['api-authentication', 'Authentication'], ['api-outbound', 'Outbound phone calls'],
  ['api-direct', 'Direct WebSocket sessions'], ['api-tracking', 'Track a call'], ['api-errors', 'Errors and limits'],
];
const documentationGroups = [
  { title: 'Platform documentation', sections: [...workspaceGuides, ...adminGuides].map(({ id, title }) => [id, title]) },
  { title: 'API documentation', sections: apiSections },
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
        <div className="api-docs-nav-groups">{documentationGroups.map(group => <div className="api-docs-nav-group" key={group.title}>
          <div className="api-docs-nav-group-label">{group.title}</div>
          <nav>{group.sections.map(([id, label]) => <a key={id} href={`#${id}`} className={activeSection === id ? 'is-active' : ''}
            ref={activeSection === id ? activeNavLink : undefined} aria-current={activeSection === id ? 'location' : undefined}
            onClick={() => setActiveSection(id)}>{label}</a>)}</nav>
        </div>)}</div>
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
