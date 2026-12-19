import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'

import App from './App'
import { AuthGate } from './features/auth/AuthGate'
import { AuthProvider } from './features/auth/AuthProvider'
import './index.css'

/**
 * Entry point.
 *
 * `AuthProvider` owns the token provider and hands it to the API client, so
 * this file no longer configures one. Two modes, chosen by whether
 * `VITE_CLERK_PUBLISHABLE_KEY` is set — see `features/auth/config.ts` for what
 * each means and why the development fallback is not a second authentication
 * system.
 *
 * `AuthGate` sits between the provider and the app because the app assumes a
 * session: every conversation call is authenticated, and rendering the shell
 * to a signed-out visitor would mean a sidebar full of 401s.
 */
const container = document.getElementById('root')
if (!container) {
  throw new Error('Root element #root is missing from index.html')
}

createRoot(container).render(
  <StrictMode>
    <BrowserRouter>
      <AuthProvider>
        <AuthGate>
          <App />
        </AuthGate>
      </AuthProvider>
    </BrowserRouter>
  </StrictMode>,
)
