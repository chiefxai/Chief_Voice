import { createContext, ReactNode, useContext, useEffect, useMemo, useState } from 'react';
import { CssBaseline, createTheme, ThemeProvider } from '@mui/material';

type ColorMode = 'dark' | 'light';
type ColorModeContextValue = { mode: ColorMode; toggleMode: () => void };
const ColorModeContext = createContext<ColorModeContextValue | null>(null);

function initialMode(): ColorMode {
  try { return localStorage.getItem('chiefvoice.colorMode') === 'light' ? 'light' : 'dark'; }
  catch { return 'dark'; }
}

export function ColorModeProvider({ children }: { children: ReactNode }) {
  const [mode, setMode] = useState<ColorMode>(initialMode);
  const theme = useMemo(() => createTheme({
    palette: {
      mode,
      primary: mode === 'dark'
        ? { main: '#9b79ff', light: '#c4b5fd', dark: '#7954df' }
        : { main: '#7552c7', light: '#9478d7', dark: '#5f40ac' },
      secondary: mode === 'dark'
        ? { main: '#b8a1ff', light: '#d8ccff', dark: '#8062dc' }
        : { main: '#5c5c5c', light: '#777777', dark: '#333333' },
      success: { main: '#28866c' }, error: { main: '#bf435b' }, warning: { main: '#a76519' },
      background: mode === 'dark'
        ? { default: '#08070e', paper: '#11101a' }
        : { default: '#f6f6f6', paper: '#ffffff' },
      text: mode === 'dark'
        ? { primary: '#f3f0fb', secondary: '#a9a3b8' }
        : { primary: '#1f1f1f', secondary: '#666666' },
      divider: mode === 'dark' ? 'rgba(190, 174, 255, 0.14)' : 'rgba(0, 0, 0, 0.12)',
    },
    typography: {
      fontFamily: '"DM Sans", "Segoe UI", sans-serif',
      h1: { fontFamily: '"Space Grotesk", sans-serif', letterSpacing: '-0.045em', fontWeight: 650 },
      h2: { fontFamily: '"Space Grotesk", sans-serif', letterSpacing: '-0.04em', fontWeight: 650 },
      h3: { fontFamily: '"Space Grotesk", sans-serif', letterSpacing: '-0.035em', fontWeight: 600 },
      h4: { fontFamily: '"Space Grotesk", sans-serif', letterSpacing: '-0.03em', fontWeight: 600 },
      h5: { fontFamily: '"Space Grotesk", sans-serif', letterSpacing: '-0.025em', fontWeight: 600 },
      h6: { fontFamily: '"Space Grotesk", sans-serif', letterSpacing: '-0.02em', fontWeight: 600 },
      button: { textTransform: 'none', fontWeight: 600 },
    },
    shape: { borderRadius: 12 },
    components: {
      MuiButton: { defaultProps: { disableElevation: true } },
      MuiTextField: { defaultProps: { size: 'small' } },
      MuiPaper: { styleOverrides: { root: { backgroundImage: 'none' } } },
      MuiDialog: { styleOverrides: { paper: { backgroundImage: 'none' } } },
    },
  }), [mode]);
  useEffect(() => {
    document.documentElement.dataset.theme = mode;
    try { localStorage.setItem('chiefvoice.colorMode', mode); } catch { /* Theme still applies for this session. */ }
  }, [mode]);
  const context = useMemo(() => ({ mode, toggleMode: () => setMode(value => value === 'dark' ? 'light' : 'dark') }), [mode]);
  return <ColorModeContext.Provider value={context}>
    <ThemeProvider theme={theme}><CssBaseline />{children}</ThemeProvider>
  </ColorModeContext.Provider>;
}

export function useColorMode() {
  const value = useContext(ColorModeContext);
  if (!value) throw new Error('useColorMode requires ColorModeProvider');
  return value;
}
