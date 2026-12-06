import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { FilePreviewProvider } from './components/FilePreview';
import { App } from './App';
import './styles/tokens.css';
import './styles/app.css';
import './styles/workplace.css';

const container = document.getElementById('root');
if (!container) throw new Error('Не найден корневой элемент #root');

createRoot(container).render(
  <StrictMode>
    <FilePreviewProvider><App /></FilePreviewProvider>
  </StrictMode>,
);
