import { FormEvent, useState } from 'react';
import { Alert, Button, Paper, Stack, TextField, Typography } from '@mui/material';
import { AudioLines } from 'lucide-react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { errorMessage, login, register } from './api';
import { recordUiAction } from './telemetry';
import { LoadingState } from './LoadingState';

function Brand() {
  return <div className="auth-brand"><span className="brand-mark" aria-hidden="true">{[12, 23, 33, 19, 28, 13].map((h, i) => <i key={i} style={{ height: h }} />)}</span>
    <span>ChiefVoice</span></div>;
}

export default function AuthPage() {
  const queryClient = useQueryClient();
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [workspace, setWorkspace] = useState('My workspace');
  const [password, setPassword] = useState('');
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
  return <main className="auth-screen"><Paper className="auth-card" elevation={0}>
    <Brand />
    <div className="auth-heading"><div className="auth-icon"><AudioLines size={22} /></div>
      <div><Typography variant="h1" component="h1">{creating ? 'Create your account' : 'Welcome back'}</Typography>
        <Typography color="text.secondary">{creating ? 'Start a workspace for your voice agents.' : 'Sign in to your ChiefVoice workspace.'}</Typography></div>
    </div>
    <form onSubmit={submit}><Stack spacing={2}>
      {creating && <><TextField label="Your name" autoComplete="name" required value={name} onChange={e => setName(e.target.value)} />
        <TextField label="Workspace name" required value={workspace} onChange={e => setWorkspace(e.target.value)} /></>}
      <TextField label="Email" type="email" autoComplete="email" required value={email} onChange={e => setEmail(e.target.value)} />
      <TextField label="Password" type="password" autoComplete={creating ? 'new-password' : 'current-password'} required
        inputProps={{ minLength: creating ? 12 : 1, maxLength: 128 }} value={password} onChange={e => setPassword(e.target.value)} />
      {creating && <Typography className="auth-hint" variant="caption">Use 12 or more characters. You’ll be the owner of this workspace.</Typography>}
      {mutation.isError && <Alert severity="error">{errorMessage(mutation.error)}</Alert>}
      <Button type="submit" variant="contained" size="large" disabled={mutation.isPending}>
        {mutation.isPending ? <LoadingState label={creating ? 'Creating account…' : 'Signing in…'} variant="compact" className="app-loading-button" /> : creating ? 'Create account' : 'Sign in'}
      </Button>
      <Button type="button" onClick={() => { recordUiAction('auth', 'switch_form'); setCreating(value => !value); mutation.reset(); }}>
        {creating ? 'Already have an account? Sign in' : 'Create an account'}
      </Button>
    </Stack></form>
  </Paper></main>;
}
