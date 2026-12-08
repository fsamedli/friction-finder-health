import { lazy } from 'react'
import { Navigate, Route, Routes, useLocation, useParams } from 'react-router-dom'
import Shell from './components/Shell'
import WorkspaceReturn from './components/WorkspaceReturn'
import { StoreProvider } from './lib/store'
import Today from './pages/Today'
// Today loads with the app; every other screen is fetched when first opened (smaller first load).
const Teams = lazy(() => import('./pages/Teams'))
const Investigate = lazy(() => import('./pages/Investigate'))
const Plans = lazy(() => import('./pages/Plans'))
const PlanDetail = lazy(() => import('./pages/PlanDetail'))
const Review = lazy(() => import('./pages/Review'))
const Insights = lazy(() => import('./pages/Insights'))
const Ask = lazy(() => import('./pages/Ask'))
const DataSources = lazy(() => import('./pages/DataSources'))
const Sus = lazy(() => import('./pages/Sus'))
// v0.11 pass 1: the product front door and the admin Settings area
const AccountSettings = lazy(() => import('./pages/AccountSettings'))
const Costs = lazy(() => import('./pages/settings/Costs'))
const Quality = lazy(() => import('./pages/settings/Quality'))
const Members = lazy(() => import('./pages/settings/Members'))
const About = lazy(() => import('./pages/settings/About'))

// v0.7 tabs map to the questions on the v0.8 Investigate screen.
const TAB_TO_FOCUS: Record<string, string> = { overview: 'real', drivers: 'explain', evidence: 'explain', plan: 'act' }

// Every older URL keeps working (README, demo scripts, judges' bookmarks).
const ToInvestigate = ({ tab }: { tab?: string }) => {
  const { teamId } = useParams()
  const loc = useLocation()
  const t = tab ?? new URLSearchParams(loc.search).get('tab') ?? ''
  const focus = TAB_TO_FOCUS[t]
  return <Navigate to={`/investigate/${teamId}${focus ? `?focus=${focus}&tab=${t || 'overview'}` : ''}`} replace />
}
const ToReview = () => { const { planId } = useParams(); return <Navigate to={planId ? `/review/${planId}` : '/review'} replace /> }

export default function App() {
  return (
    <StoreProvider>
        <WorkspaceReturn />
        <Routes>
          <Route path="signin" element={<p role="status">Opening your workspace…</p>} />
          <Route element={<Shell />}>
            <Route index element={<Today />} />
            <Route path="account" element={<AccountSettings />} />
            <Route path="investigate" element={<Teams />} />
            <Route path="investigate/:teamId" element={<Investigate />} />
            <Route path="plans" element={<Plans />} />
            <Route path="plans/:planId" element={<PlanDetail />} />
            <Route path="review" element={<Review />} />
            <Route path="review/:planId" element={<Review />} />
            <Route path="insights" element={<Insights />} />
            <Route path="ask" element={<Ask />} />
            <Route path="settings" element={<Navigate to="/settings/data" replace />} />
            <Route path="settings/data" element={<DataSources />} />
            <Route path="settings/costs" element={<Costs />} />
            <Route path="settings/quality" element={<Quality />} />
            <Route path="settings/members" element={<Members />} />
            <Route path="settings/about" element={<About />} />
            <Route path="study/sus" element={<Sus />} />
            {/* v0.10 URLs (README, demo script, judges' bookmarks) */}
            <Route path="data" element={<Navigate to="/settings/data" replace />} />
            <Route path="value" element={<Navigate to="/settings/costs" replace />} />
            <Route path="trust" element={<Navigate to="/settings/quality" replace />} />
            {/* v0.7 routes */}
            <Route path="teams" element={<Navigate to="/investigate" replace />} />
            <Route path="teams/:teamId" element={<ToInvestigate />} />
            <Route path="impact" element={<Navigate to="/review" replace />} />
            <Route path="impact/:planId" element={<ToReview />} />
            {/* v0.6 routes */}
            <Route path="why/:teamId" element={<ToInvestigate tab="overview" />} />
            <Route path="plan/:teamId" element={<ToInvestigate tab="plan" />} />
            <Route path="proof/:planId" element={<ToReview />} />
            <Route path="hood" element={<Navigate to="/settings/quality" replace />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Route>
        </Routes>
    </StoreProvider>
  )
}
