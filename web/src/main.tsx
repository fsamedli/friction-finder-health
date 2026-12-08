import { lazy, StrictMode, Suspense } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Route, Routes } from 'react-router-dom'
import './index.css'
import Welcome from './pages/Welcome'

const AdminJoin = lazy(() => import('./pages/AdminJoin'))
const AccountGate = lazy(() => import('./components/AccountGate'))
const App = lazy(() => import('./App'))

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <BrowserRouter>
      <Routes>
        <Route path="/join" element={<Suspense fallback={<main role="status">Opening invitation…</main>}><AdminJoin /></Suspense>} />
        <Route path="/welcome" element={<Welcome />} />
        <Route path="/request/demo" element={<Welcome kind="demo" />} />
        <Route path="/request/invitation" element={<Welcome kind="invitation" />} />
        <Route path="*" element={<Suspense fallback={<main className="ff-public ff-form-main">Opening Friction Fixer…</main>}><AccountGate><App /></AccountGate></Suspense>} />
      </Routes>
    </BrowserRouter>
  </StrictMode>,
)
