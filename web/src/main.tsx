import '@astryxdesign/core/reset.css';
import '@astryxdesign/core/astryx.css';
import {StrictMode, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {Theme} from '@astryxdesign/core/theme';
import {themes, defaultThemeSlug} from './astryx-themes';
import App from './App';

type Mode = 'light' | 'dark';

// Light by default like plmux. `?theme=dark` picks the mode for a booth display, and the choice is remembered.
function initialMode(): Mode {
  const fromUrl = new URLSearchParams(location.search).get('theme');
  const saved = fromUrl ?? localStorage.getItem('utone-tuner-theme');
  return saved === 'dark' ? 'dark' : 'light';
}

function Root() {
  const [mode, setMode] = useState<Mode>(initialMode);
  function toggle() {
    const next = mode === 'dark' ? 'light' : 'dark';
    setMode(next);
    try {
      localStorage.setItem('utone-tuner-theme', next);
    } catch {
      // private mode: the switch still works for this page
    }
  }
  return (
    <Theme theme={themes[defaultThemeSlug as keyof typeof themes]} mode={mode}>
      <App mode={mode} onToggleMode={toggle} />
    </Theme>
  );
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <Root />
  </StrictMode>,
);
