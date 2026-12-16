import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import { initTheme } from './hooks/use-theme'
import { installUnhandledFilter } from './source/with-toasts'

initTheme()
installUnhandledFilter()

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)

// Exposed for the Playwright smoke test and for poking around in devtools.
import { getStore } from './store/store'
;(window as unknown as { __sutra: unknown }).__sutra = getStore()
