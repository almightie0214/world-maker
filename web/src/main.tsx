import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '@astryxdesign/core/reset.css';
import '@astryxdesign/core/astryx.css';
import '@astryxdesign/theme-neutral/theme.css';
import { Shell } from './shell/Shell';

createRoot(document.getElementById('root')!).render(<StrictMode><Shell /></StrictMode>);
