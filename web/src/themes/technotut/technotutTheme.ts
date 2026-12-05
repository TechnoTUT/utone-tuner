import {defineTheme} from '@astryxdesign/core/theme';
import {neutralTheme} from '@astryxdesign/theme-neutral/built';

// TechnoTUT tools (plmux, moip-toolkit) share this look: the brand red on cool slate neutrals,
// rounded cards, and Inter with Japanese fallbacks.
export const technotutTheme = defineTheme({
  name: 'technotut',
  extends: neutralTheme,
  color: {
    accent: ['#C7000A', '#E61E29'],
    neutralStyle: 'cool',
  },
  typography: {
    body: {family: 'Inter Variable', fallbacks: 'ui-sans-serif, system-ui, sans-serif'},
    heading: {family: 'Inter Variable', fallbacks: 'ui-sans-serif, system-ui, sans-serif'},
  },
  radius: {base: 8, multiplier: 1},
  // slate surfaces: a light gray page with white cards (slate-50 / 200 / 900 / 950 in plmux)
  tokens: {
    '--color-background-body': ['#F8FAFC', '#020617'],
    '--color-background-surface': ['#FFFFFF', '#0F172A'],
    '--color-background-card': ['#FFFFFF', '#0F172A'],
    '--color-background-popover': ['#FFFFFF', '#1E293B'],
    '--color-border': ['#E2E8F0', '#1E293B'],
  },
});
