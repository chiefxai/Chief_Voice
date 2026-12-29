import React from 'react';
import ReactDOM from 'react-dom/client';
import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import App from './App';
import { ToastProvider } from './ToastProvider';
import { emitGlobalToast } from './toastEvents';
import { errorMessage } from './api';
import { ColorModeProvider } from './ColorModeProvider';
import { BrowserRouter } from 'react-router-dom';
import './styles.css';

const client = new QueryClient({
  mutationCache: new MutationCache({ onError: error => {
    if (error instanceof Error && error.message === 'invalid_schema_json') return;
    emitGlobalToast(errorMessage(error), 'error');
  } }),
  queryCache: new QueryCache({ onError: (error, query) => {
    if (query.queryKey[0] === 'auth-session') return;
    emitGlobalToast(errorMessage(error), 'error');
  } }),
  defaultOptions: { queries: { staleTime: 2 * 60_000, retry: 1, refetchOnWindowFocus: false, refetchOnMount: false } },
});
ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode><BrowserRouter><ColorModeProvider><QueryClientProvider client={client}>
    <ToastProvider><App /></ToastProvider>
  </QueryClientProvider></ColorModeProvider></BrowserRouter></React.StrictMode>
);
