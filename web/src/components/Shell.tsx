import { rehearsalKey } from '../lib/account'
import { useAccount, useCanOpenSettings } from './AccountGate'
import { Suspense, useEffect, useRef, useState, type ReactNode } from 'react'
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import {
  Bell, Building2, CalendarClock, ChevronDown, ClipboardList, Database, Info, LayoutDashboard, LineChart,
  Menu, RotateCcw, Search, ShieldCheck, Sparkles, TrendingUp, X,
} from 'lucide-react'
import { api, type Board, type Plan } from '../lib/api'
import { longDate } from '../lib/format'
import { reviewWord } from '../lib/labels'
import { DETECT, PERSONA, REVIEW, useStore, visiblePlans, type Role } from '../lib/store'
import { PageSkeleton, cx } from './ui'
import DemoGuide, { StartDemo, useDemo } from './DemoGuide'
import StudyBar, { studyOn } from './Study'

type NavItem = { to: string; label: string; icon: ReactNode; end?: boolean; group?: string }
// v0.11 pass 1 (Prof. Hall, Nov 3: "look like software"): the manager sees the workflow and nothing that explains it.
const NAV: NavItem[] = [
  { to: '/', label: 'Today', icon: <LayoutDashboard size={17} />, end: true },
  { to: '/investigate', label: 'Investigate', icon: <Search size={17} /> },
  { to: '/plans', label: 'Action plans', icon: <ClipboardList size={17} /> },
  { to: '/review', label: 'Review', icon: <TrendingUp size={17} /> },
  { to: '/ask', label: 'Ask', icon: <Sparkles size={17} /> },
]
// The workspace admin (the customer's analyst) also sees Settings: data and feeds, unit costs, quality, about.
const SETTINGS_NAV: NavItem[] = [
  { to: '/settings/data', label: 'Data & feeds', icon: <Database size={17} />, group: 'Settings' },
  { to: '/settings/costs', label: 'Costs and value', icon: <LineChart size={17} />, group: 'Settings' },
  { to: '/settings/quality', label: 'Quality', icon: <ShieldCheck size={17} />, group: 'Settings' },
  { to: '/settings/about', label: 'About', icon: <Info size={17} />, group: 'Settings' },
]

const DEMO_MODE_KEY = 'ff.demo_mode'
/** Presenter aids (Start demo, the guided overlay) show only after opening any URL with ?demo=1 once in this browser;
 *  ?demo=0 turns them off again. A customer never sees them. */
function useDemoMode(search: string): boolean {
  const q = new URLSearchParams(search).get('demo')
  if (q === '1') { try { localStorage.setItem(DEMO_MODE_KEY, '1') } catch { /* private mode */ } return true }
  if (q === '0') { try { localStorage.removeItem(DEMO_MODE_KEY); localStorage.removeItem('ff.demo') } catch { /* private mode */ } return false }
  try { return localStorage.getItem(DEMO_MODE_KEY) === '1' } catch { return false }
}

function Sidebar({ onNavigate }: { onNavigate?: () => void }) {
  const loc = useLocation()
  const { role } = useStore()
  const items = role === 'admin' ? [...NAV, ...SETTINGS_NAV] : NAV
  const isActive = (to: string, end?: boolean) => (end ? loc.pathname === to : loc.pathname.startsWith(to))
  return (
    <div className="flex h-full flex-col bg-side text-side-fg">
      <div className="flex items-center gap-2.5 px-4 h-16 border-b border-side-line">
        <NavLink to="/welcome" aria-label="Friction Fixer welcome page" onClick={onNavigate}><img src="/friction-fixer-navy.png" alt="Friction Fixer" width="680" height="130" className="w-44 max-w-full h-auto" /></NavLink>
      </div>
      <nav className="flex-1 overflow-y-auto px-3 py-4 space-y-0.5">
        {items.map((n, i) => {
          const header = n.group && n.group !== items[i - 1]?.group ? n.group : null
          const on = isActive(n.to, n.end)
          return (
            <div key={n.to}>
              {header && <div className="px-2.5 pt-5 pb-1.5 text-[11px] font-semibold uppercase tracking-wider text-side-mute">{header}</div>}
              <NavLink to={n.to} end={n.end} onClick={onNavigate}
                className={cx('flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-[14px] font-medium transition-colors', on ? 'bg-side-active text-white' : 'text-side-fg hover:bg-side-hover hover:text-white')}>
                <span className={on ? 'text-brand-500' : 'text-side-mute'}>{n.icon}</span>{n.label}
              </NavLink>
            </div>
          )
        })}
      </nav>
      <div className="m-3 rounded-xl border border-side-line bg-side-hover/60 p-3 text-[12.5px] text-side-mute">
        <ul className="space-y-1.5">
          <li className="flex items-center gap-2"><span className="h-2 w-2 rounded-full bg-brand-500" />Computed by code</li>
          <li className="flex items-center gap-2"><span className="h-2 w-2 rounded-full bg-act" />Needs your decision</li>
          <li className="flex items-center gap-2"><span className="h-2 w-2 rounded-full bg-ai" />Written by AI, checked</li>
        </ul>
      </div>
    </div>
  )
}

function useOutside(open: boolean, close: () => void) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const h = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) close() }
    document.addEventListener('mousedown', h); return () => document.removeEventListener('mousedown', h)
  }, [open, close])
  return ref
}

function Dropdown({ trigger, children, align = 'right', width = 300, label }: { trigger: (open: boolean) => ReactNode; children: (close: () => void) => ReactNode; align?: 'left' | 'right'; width?: number; label: string }) {
  const [open, setOpen] = useState(false)
  const close = () => setOpen(false)
  const ref = useOutside(open, close)
  return (
    <div ref={ref} className="relative">
      <button onClick={() => setOpen((o) => !o)} aria-label={label} aria-expanded={open} aria-haspopup="menu" onKeyDown={(e) => { if (e.key === 'Escape') close() }}>{trigger(open)}</button>
      {open && (
        <div className={cx('absolute top-11 z-40 rounded-xl border border-border bg-surface shadow-pop animate-in', align === 'right' ? 'right-0' : 'left-0')} style={{ width: `min(${width}px, calc(100vw - 24px))` }}>
          {children(close)}
        </div>
      )}
    </div>
  )
}

function Notifications() {
  const { asOf, siteId } = useStore()
  const nav = useNavigate()
  const [items, setItems] = useState<{ tone: 'crit' | 'warn' | 'brand'; title: string; sub: string; to: string }[]>([])
  useEffect(() => {
    let live = true
    Promise.all([api.board(siteId, asOf), api.plans()]).then(async ([b, all]: [Board, Plan[]]) => {
      const plans = visiblePlans(all, asOf)
      const results = await Promise.all(plans.map((p) => api.result(p.id, asOf)))
      if (!live) return
      const out: typeof items = []
      b.teams.filter((t) => t.status === 'red').forEach((t) => out.push({ tone: 'crit', title: `${t.team_name}: operations and engagement both moved`, sub: `${b.site} · ${t.signal}`, to: `/investigate/${t.team_id}` }))
      b.teams.filter((t) => t.status === 'amber').slice(0, 2).forEach((t) => out.push({ tone: 'warn', title: `${t.team_name}: watch`, sub: `${b.site} · ${t.signal}`, to: `/investigate/${t.team_id}` }))
      plans.forEach((p, i) => {
        const r = results[i]
        if (r.status === 'ok') out.push({ tone: 'brand', title: `Review ready: ${p.team_label}`, sub: `${r.kpi_label}: ${reviewWord(r.verdict)}`, to: `/review/${p.id}` })
        else if (r.status === 'not_reached') out.push({ tone: 'brand', title: `Plan in progress: ${p.team_label}`, sub: `Review in ${r.days_to_go} days`, to: `/review/${p.id}` })
      })
      setItems(out)
    }).catch(() => setItems([]))
    return () => { live = false }
  }, [asOf, siteId])
  const dot = { crit: 'bg-crit', warn: 'bg-warn', brand: 'bg-brand' }
  return (
    <Dropdown width={360} label={`Notifications${items.length ? `, ${items.length}` : ''}`} trigger={() => (
      <span className="relative flex h-9 w-9 items-center justify-center rounded-lg text-fg-mute hover:bg-canvas hover:text-fg">
        <Bell size={18} />
        {items.length > 0 && <span className="absolute right-1.5 top-1.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-crit px-1 text-[10px] font-semibold text-white">{items.length}</span>}
      </span>
    )}>
      {(close) => (
        <div>
          <div className="px-4 py-3 border-b border-border font-semibold text-[13.5px]">Notifications</div>
          {items.length === 0 ? <div className="px-4 py-6 text-[13px] text-fg-mute">Nothing needs attention.</div> : (
            <ul className="max-h-80 overflow-y-auto scroll-thin">
              {items.map((i, k) => (
                <li key={k}>
                  <button onClick={() => { nav(i.to); close() }} className="flex w-full gap-3 px-4 py-3 text-left hover:bg-canvas">
                    <span className={cx('mt-1.5 h-2 w-2 shrink-0 rounded-full', dot[i.tone])} />
                    <span><span className="block text-[13px] font-medium text-fg">{i.title}</span><span className="block text-[12px] text-fg-mute">{i.sub}</span></span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </Dropdown>
  )
}

function DemoClock() {
  const { asOf, setAsOf } = useStore()
  const opts = [{ v: DETECT, t: 'Sept 15, 2026', s: 'Wave 2 survey results arrive' }, { v: REVIEW, t: 'Nov 30, 2026', s: 'Med-Surg Night plan review date' }]
  return (
    <Dropdown width={300} label={`Demo clock: as of ${longDate(asOf)}`} trigger={(open) => (
      <span className={cx('flex h-9 items-center gap-2 rounded-lg border px-3 text-[13px] font-medium', open ? 'border-brand ring-4 ring-brand/10' : 'border-border-strong hover:bg-canvas')}>
        <CalendarClock size={15} className="text-brand-700" />
        <span className="hidden sm:inline text-fg-mute">As of</span> {longDate(asOf).replace(', 2026', '')}
        <ChevronDown size={14} className="text-fg-faint" />
      </span>
    )}>
      {(close) => (
        <div className="p-1.5">
          <div className="px-2.5 pt-2 pb-1.5 text-[11px] font-semibold uppercase tracking-wider text-fg-faint">Demo clock</div>
          {opts.map((o) => (
            <button key={o.v} onClick={() => { setAsOf(o.v); close() }}
              className={cx('flex w-full items-start gap-2.5 rounded-lg px-2.5 py-2 text-left hover:bg-canvas', asOf === o.v && 'bg-brand-50')}>
              <span className={cx('mt-1.5 h-2 w-2 rounded-full', asOf === o.v ? 'bg-brand' : 'bg-border-strong')} />
              <span><span className="block text-[13px] font-medium">{o.t}</span><span className="block text-[12px] text-fg-mute">{o.s}</span></span>
            </button>
          ))}
          <p className="px-2.5 py-2 text-[11.5px] text-fg-mute border-t border-border mt-1">Moves the whole workspace in time.</p>
        </div>
      )}
    </Dropdown>
  )
}

function UserMenu() {
  const [resetting, setResetting] = useState(false)
  const [resetError, setResetError] = useState<string | null>(null)
  const { role, setRole, setSiteId, meta } = useStore()
  const account=useAccount()
  if(account) return <Dropdown width={280} label="Account menu" trigger={()=> <span className="flex items-center gap-2 rounded-lg p-1 sm:pr-2 hover:bg-canvas">
    <span className="flex h-8 w-8 items-center justify-center rounded-full bg-brand-100 text-xs font-semibold text-brand-900">{account.identity.name.trim().slice(0,1).toUpperCase()}</span>
    <span className="hidden max-w-40 truncate text-sm font-medium md:block">{account.identity.name}</span>
    <ChevronDown size={14} className="hidden sm:block text-fg-mute" />
  </span>}>
    {close=> <div className="space-y-3 p-3 text-sm"><p>{account.member.name} · {account.member.role}</p>
      {account.identity.memberships.length>1 && <label>Workspace<select aria-label="Workspace" value={account.member.id} onChange={e=>account.change(e.target.value)}>{account.identity.memberships.map(m=><option key={m.id} value={m.id}>{m.name}</option>)}</select></label>}
      <NavLink className="block underline" to="/account" onClick={close}>Account settings</NavLink>
      {account.member.role==='admin' && <NavLink className="block underline" to="/settings/members" onClick={close}>Invitations and requests</NavLink>}
      <button className="underline" onClick={account.logout}>Sign out</button></div>}</Dropdown>
  const p = PERSONA[role]
  const pick = (r: Role) => { setRole(r); if (r === 'manager') setSiteId(1) }
  return (
    <Dropdown width={280} label={`User menu: ${p.name}`} trigger={() => (
      <span className="flex items-center gap-2 rounded-lg p-1 sm:pr-2 hover:bg-canvas">
        <span className="flex h-8 w-8 items-center justify-center rounded-full bg-brand-100 text-[12px] font-semibold text-brand-900">{p.initials}</span>
        <span className="hidden md:block text-left leading-tight"><span className="block text-[13px] font-medium">{p.name}</span><span className="block text-[11.5px] text-fg-mute">{role === 'manager' ? (meta?.user_title ?? 'Manager') : role === 'hr' ? 'People analytics' : 'Workspace admin'}</span></span>
        <ChevronDown size={14} className="hidden sm:block text-fg-faint" />
      </span>
    )}>
      {(close) => (
        <div className="p-1.5">
          <div className="px-2.5 pt-2 pb-1.5 text-[11px] font-semibold uppercase tracking-wider text-fg-faint">View as</div>
          {(['manager', 'hr', 'admin'] as Role[]).map((r) => (
            <button key={r} onClick={() => { pick(r); close() }} className={cx('flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left hover:bg-canvas', role === r && 'bg-brand-50')}>
              <span className="flex h-7 w-7 items-center justify-center rounded-full bg-canvas ring-1 ring-border text-[11px] font-semibold">{PERSONA[r].initials}</span>
              <span><span className="block text-[13px] font-medium">{PERSONA[r].name}</span><span className="block text-[11.5px] text-fg-mute">{PERSONA[r].title}</span></span>
            </button>
          ))}
          <div className="border-t border-border mt-1" />
          <button disabled={resetting} onClick={async () => {
            setResetting(true); setResetError(null)
            try {
              await api.resetDemo()
              Object.keys(localStorage).filter((k) => k.startsWith(rehearsalKey('ff.draft.'))).forEach((k) => localStorage.removeItem(k))
              localStorage.setItem(rehearsalKey('ff.asof'), DETECT); localStorage.setItem(rehearsalKey('ff.site'), '1'); localStorage.setItem(rehearsalKey('ff.team'), '4'); localStorage.setItem(rehearsalKey('ff.role'), 'manager')
              close(); window.location.assign('/')
            } catch { setResetError('Reset did not finish. Try again.'); setResetting(false) }
          }}
            className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-[13px] text-fg-mute hover:bg-canvas hover:text-fg disabled:opacity-50">
            <RotateCcw size={14} /> {resetting ? 'Resetting…' : 'Reset demo (Sept 15, clear rehearsal edits and restore unit costs)'}
          </button>
          {resetError && <p role="alert" className="px-2.5 py-2 text-[13px] text-crit-700">{resetError}</p>}
        </div>
      )}
    </Dropdown>
  )
}

function Topbar({ onMenu, onDemo, demoMode }: { onMenu: () => void; onDemo: () => void; demoMode: boolean }) {
  const { meta, siteId, setSiteId, role } = useStore()
  const account = useAccount()
  const site = meta?.site_word ?? 'site'
  return (
    <header className="sticky top-0 z-30 flex h-16 items-center gap-2 sm:gap-3 border-b border-border bg-surface px-4 lg:px-6">
      <button onClick={onMenu} className="lg:hidden rounded-lg p-1.5 sm:p-2 text-fg-mute hover:bg-canvas" aria-label="Open menu"><Menu size={20} /></button>
      <div className="hidden sm:flex items-center gap-2 text-[13px]">
        <span className="flex items-center gap-1.5 rounded-lg bg-canvas px-2.5 py-1.5 font-medium ring-1 ring-border"><Building2 size={14} className="text-fg-mute" />{account?.member.name ?? meta?.company ?? 'Workspace'}</span>
        <span className="text-fg-faint">/</span>
      </div>
      <select value={siteId} onChange={(e) => setSiteId(Number(e.target.value))} disabled={role === 'manager'}
        title={role === 'manager' ? `A ${(meta?.user_title ?? 'manager').toLowerCase()} sees their own ${site}` : `Choose a ${site}`}
        aria-label={site[0].toUpperCase() + site.slice(1)} className="h-9 min-w-0 max-w-[132px] sm:max-w-none rounded-lg border border-border-strong bg-surface px-2 sm:px-2.5 text-[13px] font-medium disabled:bg-canvas disabled:text-fg-soft focus:outline-none focus:ring-4 focus:ring-brand/10">
        {(meta?.sites ?? [{ site_id: 1, site_name: 'Lanford' }]).map((s) => <option key={s.site_id} value={s.site_id}>{s.site_name}</option>)}
      </select>
      <div className="ml-auto flex items-center gap-1.5 sm:gap-2">
        <NavLink to="/ask" aria-label="Ask a question (AI-assisted investigation)"
          className={({ isActive }) => cx('inline-flex h-9 items-center gap-1.5 rounded-lg border px-2.5 sm:px-3 text-[13px] font-medium', isActive ? 'border-ai-100 bg-ai-50 text-ai-700' : 'border-border-strong text-fg-soft hover:bg-canvas')}>
          <Sparkles size={14} className="text-ai" /><span className="hidden sm:inline">Ask</span>
        </NavLink>
        {demoMode && <StartDemo onStart={onDemo} />}
        <DemoClock />
        <Notifications />
        <div className="hidden sm:block h-6 w-px bg-border mx-1" />
        <UserMenu />
      </div>
    </header>
  )
}

/** Every screen says which date the demo clock is on and which data it is reading (v0.8). */
function ContextStrip() {
  const canManage = useCanOpenSettings()
  const loc = useLocation()
  const { asOf } = useStore()
  const [s, setS] = useState<{ active: boolean; rows?: number } | null>(null)
  useEffect(() => {
    const load = () => api.opsUpload().then(setS).catch(() => setS(null))
    load()
    window.addEventListener('ff:data-changed', load)
    return () => window.removeEventListener('ff:data-changed', load)
  }, [loc.pathname])
  const upload = !!s?.active
  return (
    <div className={cx('border-b px-4 py-1.5 text-[12.5px] lg:px-8', upload ? 'border-info-100 bg-info-50 text-info-700' : 'border-border bg-surface/70 text-fg-mute')}>
      <div className="mx-auto flex max-w-[1360px] flex-wrap items-center gap-x-3 gap-y-0.5">
        <span><span className="font-medium text-fg-soft">As of {longDate(asOf)}</span> (demo clock)</span>
        <span aria-hidden className="text-fg-faint">·</span>
        <span>{upload ? <><b className="font-medium">Your uploaded operating records</b> ({s?.rows} team-months) and synthetic survey data</> : 'Synthetic demo files'}
          {canManage && <> · <NavLink to="/settings/data" className="font-medium underline">Manage data</NavLink></>}
        </span>
      </div>
    </div>
  )
}

export default function Shell() {
  const [menu, setMenu] = useState(false)
  const loc = useLocation()
  const { asOf, siteId, role, setAsOf, setSiteId, setRole } = useStore()
  const demo = useDemo()
  const account = useAccount()
  const demoMode = useDemoMode(loc.search) && !account
  const nav = useNavigate()
  const startDemo = () => { setRole('manager'); setSiteId(1); setAsOf(DETECT); nav('/'); demo.set(0) }
  useEffect(() => { window.scrollTo(0, 0) }, [loc.pathname])  // the mobile menu closes itself via onNavigate
  const { step: demoStep, set: setDemoStep } = demo
  useEffect(() => { if (!demoMode && demoStep >= 0) setDemoStep(-1) }, [demoMode, demoStep, setDemoStep])  // no leftover tour ring when the aids are off
  return (
    <div className="min-h-full lg:pl-[248px]">
      <aside className="hidden lg:block fixed inset-y-0 left-0 w-[248px]"><Sidebar /></aside>
      {menu && (
        <div className="lg:hidden fixed inset-0 z-50">
          <div className="absolute inset-0 bg-fg/40" onClick={() => setMenu(false)} />
          <div className="absolute inset-y-0 left-0 w-[264px] animate-in">
            <Sidebar onNavigate={() => setMenu(false)} />
            <button onClick={() => setMenu(false)} className="absolute right-3 top-4 text-side-mute" aria-label="Close menu"><X size={18} /></button>
          </div>
        </div>
      )}
      <a href="#main" className="skip-link">Skip to content</a>
      <Topbar onMenu={() => setMenu(true)} onDemo={startDemo} demoMode={demoMode} />
      <ContextStrip />
      <main id="main" tabIndex={-1} key={loc.pathname + asOf + siteId + role} className="mx-auto max-w-[1360px] px-4 py-6 lg:px-8 lg:py-8">
        <Suspense fallback={<PageSkeleton />}>{account && account.member.role!=='admin' && loc.pathname.startsWith('/settings') ? <p>Workspace administrator access is required.</p> : <Outlet />}</Suspense>
      </main>
      {demoMode && <DemoGuide step={demo.step} set={demo.set} />}
      {studyOn() && <StudyBar />}
    </div>
  )
}
