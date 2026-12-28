import React from 'react';
import ReactDOM from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import App from './App';
import { ToastProvider } from './ToastProvider';
import { ColorModeProvider } from './ColorModeProvider';
import { BrowserRouter } from 'react-router-dom';
import './styles.css';

const client = new QueryClient({ defaultOptions: { queries: { staleTime: 2 * 60_000, retry: 1, refetchOnWindowFocus: false, refetchOnMount: false } } });
ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode><BrowserRouter><ColorModeProvider><QueryClientProvider client={client}>
    <ToastProvider><App /></ToastProvider>
  </QueryClientProvider></ColorModeProvider></BrowserRouter></React.StrictMode>
);
