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

const sections = [
  ['overview', 'Overview'], ['authentication', 'Authentication'], ['outbound', 'Outbound phone calls'],
  ['direct', 'Direct WebSocket sessions'], ['tracking', 'Track a call'], ['errors', 'Errors and limits'],
];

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
  const [activeSection, setActiveSection] = useState('overview');
  const activeNavLink = useRef<HTMLAnchorElement | null>(null);
  useEffect(() => {
    const observer = new IntersectionObserver(entries => {
      const visible = entries.filter(entry => entry.isIntersecting)
        .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
      if (visible[0]) setActiveSection(visible[0].target.id);
    }, { rootMargin: '-96px 0px -70% 0px', threshold: 0 });
    sections.forEach(([id]) => {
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
        <div className="api-docs-sidebar-label"><BookOpen size={16} /> API guide</div>
        <nav>{sections.map(([id, label]) => <a key={id} href={`#${id}`} className={activeSection === id ? 'is-active' : ''}
          ref={activeSection === id ? activeNavLink : undefined} aria-current={activeSection === id ? 'location' : undefined}
          onClick={() => setActiveSection(id)}>{label}</a>)}</nav>
      </aside>
      <main className="api-docs-content">
        <div className="api-docs-eyebrow"><Code2 size={15} /> DEVELOPER DOCUMENTATION</div>
        <h1>Make voice calls with the ChiefVoice API</h1>
        <p className="api-docs-lead">Use a workspace API key to start outbound phone calls or create a direct browser and mobile voice session.</p>

        <section id="overview" className="api-doc-section">
          <h2>Overview</h2>
          <p>Call endpoints are scoped to a workspace. Use that workspace’s ID in the URL and a workspace API key in the Authorization header. Keep API keys on your server; do not put them in browser or mobile client code.</p>
          <div className="api-doc-callout"><strong>Base URL</strong><code>https://voice.elvoryx.in</code></div>
        </section>

        <section id="authentication" className="api-doc-section">
          <h2>Authentication</h2>
          <p>Create a key in your workspace’s <strong>Settings → API keys</strong>. The key is shown once when created. Send it as a bearer token on each API request.</p>
          <CodeBlock language="http">{'Authorization: Bearer YOUR_WORKSPACE_API_KEY'}</CodeBlock>
          <p className="api-doc-muted">A key only grants access to its workspace. Revoke it from Settings if it is exposed or no longer needed.</p>
        </section>

        <section id="outbound" className="api-doc-section">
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

        <section id="direct" className="api-doc-section">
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

        <section id="tracking" className="api-doc-section">
          <h2>Track a call</h2>
          <p>Poll an outbound batch to read its status and job results:</p>
          <CodeBlock language="http">{'GET /customers/{workspace_id}/outbound/{batch_id}'}</CodeBlock>
          <p>For an individual session, use:</p>
          <CodeBlock language="http">{'GET /customers/{workspace_id}/calls/{session_id}'}</CodeBlock>
        </section>

        <section id="errors" className="api-doc-section">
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
