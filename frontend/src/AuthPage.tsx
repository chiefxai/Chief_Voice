import { FormEvent, useState } from 'react';
import { Alert, Button, IconButton, InputAdornment, Paper, Stack, TextField, Typography } from '@mui/material';
import { AudioLines, Eye, EyeOff, Moon, Sun } from 'lucide-react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { errorMessage, login, register } from './api';
import { recordUiAction } from './telemetry';
import { LoadingState } from './LoadingState';
import { useColorMode } from './ColorModeProvider';

function Brand() {
  return <div className="auth-brand"><img className="brand-mark" src="/chiefvoice-logo.png" alt="" />
    <span>ChiefVoice</span></div>;
}

export default function AuthPage() {
  const { mode, toggleMode } = useColorMode();
  const queryClient = useQueryClient();
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [workspace, setWorkspace] = useState('My workspace');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);
  const passwordsMatch = !creating || (confirmPassword.length > 0 && password === confirmPassword);
  const mutation = useMutation({
    mutationFn: () => creating ? register(name, email, password, workspace) : login(email, password),
    onSuccess: async session => {
      queryClient.setQueryData(['auth-session'], session);
      await queryClient.invalidateQueries();
    },
  });
  function submit(event: FormEvent) {
    event.preventDefault();
    recordUiAction('auth', creating ? 'register_submitted' : 'login_submitted');
    mutation.mutate();
  }
  return <main className="auth-screen">
    <section className="auth-layout">
      <aside className="auth-aside" aria-label="ChiefVoice platform introduction">
        <Brand />
        <div className="auth-aside-copy">
          <span className="auth-aside-kicker">VOICE, IN EVERY CONVERSATION</span>
          <Typography component="h2">Build better conversations with voice AI.</Typography>
          <p>Design, test, and manage helpful voice agents from one workspace.</p>
        </div>
        <div className="auth-banner-visual" aria-hidden="true">
          <div className="auth-banner-orbit auth-banner-orbit-one" />
          <div className="auth-banner-orbit auth-banner-orbit-two" />
          <span className="auth-banner-mark"><img src="/chiefvoice-logo.png" alt="" /></span>
          <div className="auth-banner-wave">{[14, 28, 42, 23, 52, 35, 18, 44, 30, 55, 25, 41, 17, 34, 48, 21, 39, 15].map((height, index) => <i key={index} style={{ height }} />)}</div>
          <span className="auth-banner-caption">A clearer way to connect</span>
        </div>
        <span className="auth-aside-foot">CHIEFVOICE · VOICE AGENT WORKSPACE</span>
      </aside>
      <Paper className="auth-card" elevation={0}>
        <IconButton className="auth-theme-toggle" onClick={toggleMode}
          aria-label={`Switch to ${mode === 'dark' ? 'light' : 'dark'} theme`}
          title={`Switch to ${mode === 'dark' ? 'light' : 'dark'} theme`}>
          {mode === 'dark' ? <Sun size={18} /> : <Moon size={18} />}
        </IconButton>
        <div className="auth-card-brand"><Brand />
          <span className="auth-mobile-tagline">Helpful voice agents, all in one workspace.</span>
        </div>
        <div className="auth-heading"><div className="auth-icon"><AudioLines size={22} /></div>
          <div><Typography variant="h1" component="h1">{creating ? 'Create your account' : 'Welcome back'}</Typography>
            <Typography color="text.secondary">{creating ? 'Start a workspace for your voice agents.' : 'Sign in to your ChiefVoice workspace.'}</Typography></div>
        </div>
        <form onSubmit={submit}><Stack spacing={2}>
      {creating && <><TextField label="Your name" autoComplete="name" required value={name} onChange={e => setName(e.target.value)} />
        <TextField label="Workspace name" required value={workspace} onChange={e => setWorkspace(e.target.value)} /></>}
      <TextField label="Email" type="email" autoComplete="email" required value={email} onChange={e => setEmail(e.target.value)} />
      <TextField label="Password" type={showPassword ? 'text' : 'password'} autoComplete={creating ? 'new-password' : 'current-password'} required
        inputProps={{ minLength: creating ? 12 : 1, maxLength: 128 }} value={password} onChange={e => setPassword(e.target.value)}
        slotProps={{ input: { endAdornment: <InputAdornment position="end"><IconButton type="button" className="auth-password-toggle"
          aria-label={showPassword ? 'Hide password' : 'Show password'} edge="end" onClick={() => setShowPassword(value => !value)}>
          {showPassword ? <EyeOff size={18} /> : <Eye size={18} />}
        </IconButton></InputAdornment> } }} />
      {creating && <TextField label="Confirm password" type={showConfirmPassword ? 'text' : 'password'} autoComplete="new-password" required
        inputProps={{ minLength: 12, maxLength: 128 }} value={confirmPassword} onChange={e => setConfirmPassword(e.target.value)}
        error={confirmPassword.length > 0 && password !== confirmPassword}
        helperText={confirmPassword.length > 0 && password !== confirmPassword ? 'Passwords do not match.' : undefined}
        slotProps={{ input: { endAdornment: <InputAdornment position="end"><IconButton type="button" className="auth-password-toggle"
          aria-label={showConfirmPassword ? 'Hide confirmation password' : 'Show confirmation password'} edge="end"
          onClick={() => setShowConfirmPassword(value => !value)}>
          {showConfirmPassword ? <EyeOff size={18} /> : <Eye size={18} />}
        </IconButton></InputAdornment> } }} />}
      {creating && <Typography className="auth-hint" variant="caption">Use 12 or more characters. You’ll be the owner of this workspace.</Typography>}
      {mutation.isError && <Alert severity="error">{errorMessage(mutation.error)}</Alert>}
      <Button type="submit" variant="contained" size="large" disabled={mutation.isPending || !passwordsMatch}>
        {mutation.isPending ? <LoadingState label={creating ? 'Creating account…' : 'Signing in…'} variant="compact" className="app-loading-button" /> : creating ? 'Create account' : 'Sign in'}
      </Button>
      <Button type="button" onClick={() => { recordUiAction('auth', 'switch_form'); setCreating(value => !value); setConfirmPassword(''); setShowPassword(false); setShowConfirmPassword(false); mutation.reset(); }}>
        {creating ? 'Already have an account? Sign in' : 'Create an account'}
      </Button>
        </Stack></form>
      </Paper>
    </section>
  </main>;
}
