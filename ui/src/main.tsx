import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import { initTheme } from './hooks/use-theme'
import { installUnhandledFilter } from './source/with-toasts'
import { initStore } from './store/store'

initTheme()
installUnhandledFilter()

// The store is ready before the first render; in mock mode that means the mock source's chunk has loaded.
void initStore().then((store) => {
  // Exposed for the Playwright smoke test and for poking around in devtools.
  ;(window as unknown as { __sutra: unknown }).__sutra = store
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <App />
    </StrictMode>,
  )
})
